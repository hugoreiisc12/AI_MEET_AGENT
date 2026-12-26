import { useEffect, useState, type FormEvent } from "react";
import { UserPlus, X } from "lucide-react";
import { api } from "../api/endpoints";
import type { Guest, MeetingDetail } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { Alert, Button, Input } from "./ui";

/** Convites da reunião (ADR-023). O convidado lê e pergunta; aqui ele só pode sair. */
export function SharePanel({ meeting, onLeft }: { meeting: MeetingDetail; onLeft: () => void }) {
  const { user } = useAuth();
  const id = meeting.meeting_id;
  const isGuest = meeting.access === "shared";
  const [guests, setGuests] = useState<Guest[]>([]);
  const [email, setEmail] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<{ tone: "error" | "success"; text: string } | null>(null);

  useEffect(() => {
    if (!isGuest) api.guests(id).then(setGuests).catch(() => setGuests([]));
  }, [id, isGuest]);

  const run = async (fn: () => Promise<string>) => {
    setBusy(true);
    setNotice(null);
    try {
      const text = await fn();
      if (text) setNotice({ tone: "success", text });
    } catch (e) {
      setNotice({ tone: "error", text: e instanceof Error ? e.message : "Não foi possível concluir" });
    } finally {
      setBusy(false);
    }
  };

  const invite = (e: FormEvent) => {
    e.preventDefault();
    void run(async () => {
      const guest = await api.share(id, email.trim());
      setGuests(await api.guests(id));
      setEmail("");
      return `${guest.name} já pode abrir esta reunião em Gravações.`;
    });
  };

  if (isGuest) {
    return (
      <div className="mt-5 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-white/8 bg-black/20 px-4 py-3">
        <p className="text-xs text-zinc-400">Você pode ler e perguntar ao agente. Alterar e apagar ficam com {meeting.owner_name || "o dono"}.</p>
        <Button variant="ghost" className="text-xs" busy={busy} onClick={() => void run(async () => { await api.unshare(id, user?.id ?? ""); onLeft(); return ""; })}>
          Sair desta reunião
        </Button>
        {notice && <Alert tone={notice.tone}>{notice.text}</Alert>}
      </div>
    );
  }

  return (
    <details className="mt-5 rounded-xl border border-white/8 bg-black/20 px-4 py-3">
      <summary className="cursor-pointer text-xs font-medium text-zinc-300">
        Compartilhar{guests.length > 0 ? ` · ${guests.length} convidado(s)` : ""}
      </summary>
      <div className="mt-3 space-y-3">
        <p className="text-xs leading-relaxed text-zinc-400">
          O convidado vê o resumo, a transcrição e toda a conversa desta reunião, inclusive o que já foi perguntado, e pode
          perguntar ao agente. Ele não vê suas outras reuniões. É preciso ter conta no Meet Agent.
        </p>
        <form onSubmit={invite} className="flex flex-col gap-2 sm:flex-row">
          <Input type="email" required aria-label="E-mail da conta de quem vai receber acesso" placeholder="pessoa@empresa.com" value={email} onChange={(e) => setEmail(e.target.value)} />
          <Button type="submit" variant="primary" busy={busy} disabled={!email.trim()}>
            <UserPlus className="h-4 w-4" /> Convidar
          </Button>
        </form>
        {notice && <Alert tone={notice.tone}>{notice.text}</Alert>}
        {guests.length > 0 && (
          <ul className="divide-y divide-white/8">
            {guests.map((g) => (
              <li key={g.id} className="flex items-center justify-between gap-3 py-2 text-xs">
                <span className="min-w-0 truncate text-zinc-200">{g.name} <span className="text-zinc-500">{g.email}</span></span>
                <Button variant="ghost" aria-label={`Tirar o acesso de ${g.name}`} busy={busy} onClick={() => void run(async () => { await api.unshare(id, g.id); setGuests(await api.guests(id)); return `${g.name} não tem mais acesso.`; })}>
                  <X className="h-4 w-4" />
                </Button>
              </li>
            ))}
          </ul>
        )}
      </div>
    </details>
  );
}
