/**
  Audio_capture.js — Captura de áudio da reunião no Google Meet
 */

(() => {
  if (window.__meetCaptureBootstropped) return;
  window. __meetCaptureBootstropped = true;

  
 // Configura o AudioContext e o MediaStreamDestination para capturar o audio 
  const penddingTracks = [];
  const seenTacks = new WeakSet();
  const sourcecount = { rtc : 0, srcObject: 0,  dom: 0 };
  let ontrack = null; 
  
      
// Enfileira os tracks de audio que chegam, evitando duplicados e contando as fontes
  function enqueueTrack(track, origin) {
    try {
      if (!track || track.kind !== 'audio' || seenTracks.has(track)) return;
      seenTracks.add(track);
      sourceCounts[origin] = (sourceCounts[origin] || 0) + 1;
      if (onTrack) onTrack(track);
      else pendingTracks.push(track);
    } catch (e) { /* nunca quebrar o Meet */ }
  }
 
  //  Captura de audio via WebRTC - hook de RTRCPeerConnection para pegar as tracks assim que chegam  
  const NativeRTC = window.RTCPeerConnection;
  if (NativeRTC) {
    const PatchedRTC = function (...args) {
      const pc = new NativeRTC(...args);
      pc.addEventListener('track', (ev) => {
        enqueueTrack(ev.track, 'rtc');
        // streams associados podem ganhar tracks depois
        (ev.streams || []).forEach((s) => {
          s.addEventListener('addtrack', (e) => enqueueTrack(e.track, 'rtc'));
        });
      });
      return pc;
    };
    PatchedRTC.prototype = NativeRTC.prototype;
    Object.setPrototypeOf(PatchedRTC, NativeRTC); // preserva estáticos
    window.RTCPeerConnection = PatchedRTC;
  }
 
  //  Captura as fontes de audio associados a elementos do DOM 
  const mediaProto = HTMLMediaElement.prototype;
  const srcObjDesc = Object.getOwnPropertyDescriptor(mediaProto, 'srcObject');
  if (srcObjDesc && srcObjDesc.set) {
    Object.defineProperty(mediaProto, 'srcObject', {
      configurable: true,
      enumerable: srcObjDesc.enumerable,
      get: srcObjDesc.get,
      set(stream) {
        try {
          if (stream && typeof stream.getAudioTracks === 'function') {
            stream.getAudioTracks().forEach((t) => enqueueTrack(t, 'srcObject'));
            stream.addEventListener?.('addtrack', (e) => enqueueTrack(e.track, 'srcObject'));
          }
        } catch (e) {}
        return srcObjDesc.set.call(this, stream);
      },
    });
  }
 
  // Captura de audio via WebAudio API - mistura todas as fontes e gera os chunks para envio ao backend 
  let ctx = null;
  let destination = null;
  let analyser = null;
  let recorder = null;
  let meter = null;
  let domObserver = null;
  let started = false;
 
  const chunks = [];
  const speakerLog = [];
  const hookedDomEls = new WeakSet();
  let attachedTracks = 0;
  let t0 = Date.now();
  let lastAudioTs = Date.now();
 
  const RMS_VOICE_THRESHOLD = 0.01;
 
  function attachTrack(track) {
    // Cada track WebRTC vira um MediaStreamSource ligado ao destino.
    try {
      const ms = new MediaStream([track]);
      const src = ctx.createMediaStreamSource(ms);
      src.connect(destination);
      attachedTracks++;
    } catch (e) {}
  }
 
  // Algumas tracks chegam antes do start() ou via src tradicional 
  function hookDomElement(el) {
    if (hookedDomEls.has(el)) return;
    try {
      if (el.srcObject && typeof el.srcObject.getAudioTracks === 'function') {
        // CORREÇÃO da v1: MediaStream NUNCA via createMediaElementSource
        el.srcObject.getAudioTracks().forEach((t) => enqueueTrack(t, 'dom'));
      } else if (el.currentSrc || el.src) {
        // src tradicional (raro no Meet): aqui sim MediaElementSource
        const source = ctx.createMediaElementSource(el);
        source.connect(destination);
        source.connect(ctx.destination); // preserva o playback do elemento
      }
      hookedDomEls.add(el);
    } catch (e) {}
  }
 
  function readActiveSpeakers() {
    // Heurísticas sobre o DOM ofuscado do Meet — valide no DevTools
    // e ajuste se necessário. O log de RMS funciona independente disso.
    const SPEAKING_SELECTORS = [
      '[data-self-name][data-speaking="true"]',
      'div[class*="speaking"i] [data-self-name]',
      'div[jscontroller][data-participant-id][class*="active"i]',
    ];
    const names = new Set();
    for (const sel of SPEAKING_SELECTORS) {
      document.querySelectorAll(sel).forEach((el) => {
        const name = el.getAttribute('data-self-name')
          || el.textContent?.trim().split('\n')[0];
        if (name) names.add(name.slice(0, 80));
      });
      if (names.size) break;
    }
    return [...names];
  }
 
  function getStateObj() {
    return {
      started,
      recording: !!recorder && recorder.state === 'recording',
      audioTracks: attachedTracks,
      pendingTracks: pendingTracks.length,
      sources: { ...sourceCounts },
      chunks: chunks.length,
      audioContextState: ctx ? ctx.state : 'not-created',
    };
  }
 
  window.__meetCapture = {
    start: () => {
      if (started) { ctx && ctx.resume(); return getStateObj(); }
      started = true;
      t0 = Date.now();
      lastAudioTs = Date.now();
 
      ctx = new AudioContext();
      destination = ctx.createMediaStreamDestination();
      analyser = ctx.createAnalyser();
      analyser.fftSize = 2048;
 
      // Liga novas chegadas e consome o que o bootstrap enfileirou
      onTrack = attachTrack;
      pendingTracks.splice(0).forEach(attachTrack);
 
      // Fallback de DOM
      document.querySelectorAll('audio, video').forEach(hookDomElement);
      domObserver = new MutationObserver((mutations) => {
        for (const m of mutations) {
          for (const node of m.addedNodes) {
            if (node.nodeType !== 1) continue;
            if (node.tagName === 'AUDIO' || node.tagName === 'VIDEO') hookDomElement(node);
            else if (node.querySelectorAll) {
              node.querySelectorAll('audio, video').forEach(hookDomElement);
            }
          }
        }
      });
      domObserver.observe(document.documentElement, { childList: true, subtree: true });
 
      // Gravação do stream agregado
      recorder = new MediaRecorder(destination.stream, {
        mimeType: 'audio/webm;codecs=opus',
        audioBitsPerSecond: 128000,
      });
      recorder.ondataavailable = (e) => { if (e.data && e.data.size > 0) chunks.push(e.data); };
      recorder.start(2000); // perda máxima de 2s em caso de crash
 
      // Medidor de energia: silêncio (S4) + log de voz (S7)
      const tap = ctx.createMediaStreamSource(destination.stream);
      tap.connect(analyser);
      const buf = new Float32Array(analyser.fftSize);
      meter = setInterval(() => {
        analyser.getFloatTimeDomainData(buf);
        let sum = 0;
        for (let i = 0; i < buf.length; i++) sum += buf[i] * buf[i];
        const rms = Math.sqrt(sum / buf.length);
        if (rms > RMS_VOICE_THRESHOLD) {
          lastAudioTs = Date.now();
          speakerLog.push({
            t: (Date.now() - t0) / 1000,
            rms: Number(rms.toFixed(4)),
            speakers: readActiveSpeakers(),
          });
        }
      }, 500);
 
      ctx.resume();
      return getStateObj();
    },
 
  // Para limpar recursos e gerar o blob final de audio em base64    
    stop: () => new Promise((resolve, reject) => {
      if (!recorder) { reject(new Error('Captura nunca foi iniciada')); return; }
      clearInterval(meter);
      domObserver && domObserver.disconnect();
      recorder.onstop = () => {
        const blob = new Blob(chunks, { type: 'audio/webm' });
        const reader = new FileReader();
        // base64 via dataURL — leve o bastante para reuniões longas
        reader.onloadend = () => resolve(String(reader.result).split(',')[1]);
        reader.onerror = () => reject(new Error('Falha ao ler blob de áudio'));
        reader.readAsDataURL(blob);
      };
      try { recorder.stop(); } catch (e) { reject(e); }
    }),
 

    // Getters para o estado interno, util e debugging 
    getSpeakerLog: () => speakerLog,
    getLastAudioTs: () => lastAudioTs,
    getState: () => getStateObj(),
    _resume: () => { ctx && ctx.resume(); },
  };
})();
 