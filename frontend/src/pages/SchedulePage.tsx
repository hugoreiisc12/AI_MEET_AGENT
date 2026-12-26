import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { CalendarPlus, Trash2 } from "lucide-react";
import { api } from "../api/endpoints";
import type { BotStatus, CalendarLink, CalendarProvider, ScheduleItem } from "../api/types";
import { Alert, Button, Card, Empty, Field, Input, Spinner, Toggle } from "../components/ui";
import { formatDate } from "../lib/format";

const STATUS: Record<ScheduleItem["status"], { label: string; tone: string }> = {
  scheduled: { label: "O bot entra no horário", tone: "text-emerald-300" },
  sending: { label: "Enviando o bot", tone: "text-amber-300" },
  sent: { label: "Bot enviado", tone: "text-zinc-300" },
  missed: { label: "Horário perdido", tone: "text-rose-300" },
  error: { label: "Falhou", tone: "text-rose-300" },
  canceled: { label: "Desligado", tone: "text-zinc-500" },
};
const ORIGIN = { manual: "Agendada por você", google: "Google Calendar", outlook: "Outlook" } as const;

const CALENDARS: { provider: CalendarProvider; label: string; placeholder: string; steps: string }[] = [
  {
    provider: "google",
    label: "Google Calendar",
    placeholder: "https://calendar.google.com/calendar/ical/…/basic.ics",
    steps: "No Google Calendar pelo computador: Configurações → sua agenda (à esquerda) → Integrar agenda → copie o “Endereço secreto no formato iCal”.",
  },
  {
    provider: "outlook",
    label: "Microsoft Outlook",
    placeholder: "https://outlook.office365.com/owa/calendar/…/calendar.ics",
    steps: "No Outlook na web: Configurações → Calendário → Calendários compartilhados → Publicar um calendário → escolha “Pode exibir todos os detalhes” → copie o link ICS.",
  },
];

const message = (e: unknown, fallback: string) => (e instanceof Error ? e.message : fallback);

/** Agora + 1 h, no formato do campo datetime-local (hora do computador). */
function defaultStart(): string {
  const d = new Date(Date.now() + 3600_000);
  d.setMinutes(0, 0, 0);
  return new Date(d.getTime() - d.getTimezoneOffset() * 60_000).toISOString().slice(0, 16);
}

export default function SchedulePage() {
  const [items, setItems] = useState<ScheduleItem[] | null>(null);
  const [links, setLinks] = useState<CalendarLink[]>([]);
  const [bot, setBot] = useState<BotStatus | null>(null);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try {
      const [list, calendars, status] = await Promise.all([api.schedule(), api.calendarLinks(), api.botStatus()]);
      setItems(list);
      setLinks(calendars);
      setBot(status);
      setError("");
    } catch (e) {
      setError(message(e, "Erro ao carregar o agendador"));
    }
  }, []);

  useEffect(() => {
    void load();
    const t = window.setInterval(load, 15_000);
    return () => window.clearInterval(t);
  }, [load]);

  const act = async (fn: () => Promise<unknown>) => {
    try {
      await fn();
      await load();
    } catch (e) {
      setError(message(e, "Não foi possível salvar"));
    }
  };

  const next = (items ?? []).filter((i) => ["scheduled", "sending", "canceled"].includes(i.status));
  const past = (items ?? []).filter((i) => ["sent", "missed", "error"].includes(i.status)).reverse();

  return (
    <div className="space-y-6">
      {bot && bot.status !== "ready" && (
        <Alert tone="warning">
          O bot não está pronto{bot.message ? `: ${bot.message}` : "."} Sem ele, os agendamentos não entram na reunião. O credenciamento fica no{" "}
          <Link to="/estudio" className="underline">Estúdio Ao Vivo</Link>.
        </Alert>
      )}
      {error && <Alert tone="error">{error}</Alert>}
      <div className="grid grid-cols-1 items-start gap-6 lg:grid-cols-12">
        <div className="space-y-6 lg:col-span-7">
          <Card title="Próximas reuniões" subtitle="O bot pede para entrar um minuto antes. Alguém na reunião precisa admiti-lo.">
            {!items && !error && <Spinner />}
            {items && next.length === 0 && <Empty title="Nada agendado." hint="Marque uma reunião ou ligue sua agenda." />}
            <ItemList items={next} onToggle={(i, on) => act(() => api.setScheduleEnabled(i.id, on))} onDelete={(i) => act(() => api.deleteSchedule(i.id))} />
          </Card>
          {past.length > 0 && (
            <Card title="Últimos 30 dias">
              <ItemList items={past} onDelete={(i) => act(() => api.deleteSchedule(i.id))} />
            </Card>
          )}
        </div>
        <div className="space-y-6 lg:col-span-5">
          <NewItem onAdded={load} />
          {CALENDARS.map((c) => (
            <CalendarCard key={c.provider} {...c} link={links.find((l) => l.provider === c.provider)} onChanged={load} />
          ))}
        </div>
      </div>
    </div>
  );
}

function ItemList({ items, onToggle, onDelete }: {
  items: ScheduleItem[];
  onToggle?: (item: ScheduleItem, on: boolean) => void;
  onDelete: (item: ScheduleItem) => void;
}) {
  return (
    <ul className="divide-y divide-white/8">
      {items.map((i) => (
        <li key={i.id} className="flex items-center justify-between gap-4 py-3 first:pt-0 last:pb-0">
          <div className="min-w-0">
            <p className="truncate text-sm font-medium text-white">{i.title}</p>
            <p className="text-xs text-zinc-400">{formatDate(i.start)} · {ORIGIN[i.origin]}</p>
            <p className={`text-xs ${STATUS[i.status].tone}`}>
              {STATUS[i.status].label}
              {i.error && `: ${i.error}`}
              {i.meeting_id && <> · <Link to={`/gravacoes/${i.meeting_id}`} className="underline">abrir a reunião</Link></>}
            </p>
          </div>
          <div className="flex shrink-0 items-center gap-2">
            {onToggle && i.status !== "sending" && (
              <Toggle checked={i.status === "scheduled"} onChange={(on) => onToggle(i, on)} label={`O bot entra em ${i.title}`} />
            )}
            {(i.origin === "manual" || !onToggle) && i.status !== "sending" && (
              <Button variant="ghost" aria-label={`Apagar ${i.title}`} onClick={() => onDelete(i)}><Trash2 className="h-4 w-4" /></Button>
            )}
          </div>
        </li>
      ))}
    </ul>
  );
}

function NewItem({ onAdded }: { onAdded: () => Promise<void> }) {
  const [title, setTitle] = useState("");
  const [url, setUrl] = useState("");
  const [start, setStart] = useState(defaultStart);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      await api.addSchedule(title.trim(), url.trim(), new Date(start).toISOString());
      setTitle("");
      setUrl("");
      await onAdded();
    } catch (err) {
      setError(message(err, "Não foi possível agendar"));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card title="Agendar uma reunião">
      <form onSubmit={submit} className="space-y-4">
        <Field label="Link da reunião">
          <Input required placeholder="https://meet.google.com/xxx-yyyy-zzz" value={url} onChange={(e) => setUrl(e.target.value)} />
        </Field>
        <Field label="Dia e hora">
          <Input required type="datetime-local" value={start} onChange={(e) => setStart(e.target.value)} />
        </Field>
        <Field label="Título (opcional)">
          <Input maxLength={200} placeholder="Sprint Planning — Semana 22" value={title} onChange={(e) => setTitle(e.target.value)} />
        </Field>
        {error && <Alert tone="error">{error}</Alert>}
        <Button type="submit" variant="primary" busy={busy} disabled={!url.trim() || !start}>
          <CalendarPlus className="h-4 w-4" /> Agendar o bot
        </Button>
      </form>
    </Card>
  );
}

function CalendarCard({ provider, label, placeholder, steps, link, onChanged }: (typeof CALENDARS)[number] & {
  link?: CalendarLink;
  onChanged: () => Promise<void>;
}) {
  const [url, setUrl] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const run = async (fn: () => Promise<unknown>) => {
    setBusy(true);
    setError("");
    try {
      await fn();
      setUrl("");
      await onChanged();
    } catch (e) {
      setError(message(e, "Não foi possível ligar a agenda"));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card
      title={label}
      subtitle={link ? `Ligado. Última leitura: ${formatDate(link.last_sync)}. Lê a agenda a cada 5 minutos.` : "O bot entra em todo evento com link de Meet, Teams ou Zoom."}
      actions={link && <Button busy={busy} onClick={() => void run(() => api.disconnectCalendar(provider))}>Desligar</Button>}
    >
      {link?.error && <Alert tone="warning">{link.error}</Alert>}
      {!link && (
        <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); void run(() => api.connectCalendar(provider, url.trim())); }}>
          <p className="text-xs leading-relaxed text-zinc-400">{steps}</p>
          <Field label="Link iCal" hint="Este link dá leitura da agenda inteira: trate como senha. Ele não volta a aparecer aqui.">
            <Input required type="password" autoComplete="off" placeholder={placeholder} value={url} onChange={(e) => setUrl(e.target.value)} />
          </Field>
          <Button type="submit" variant="primary" busy={busy} disabled={!url.trim()}>Ligar agenda</Button>
        </form>
      )}
      {error && <div className="mt-3"><Alert tone="error">{error}</Alert></div>}
    </Card>
  );
}
