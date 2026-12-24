// The browser end of a live session: WebRTC, controls and measurements.
//
// No React here. The host offers and this answers, over HTTP messages carried
// by the orchestrator. A newer offer always replaces the current connection:
// that is how a reload, or a game replacing its launcher window, recovers.

import { readSignals, sendSignal } from './sessionApi';

const FAST_POLL_MS = 400;
const SLOW_POLL_MS = 3000;
const STATS_MS = 2000;
const PAD_REPEAT_MS = 250;
const PAD_REST = '{"t":"g","b":0,"l":0,"r":0,"s":[0,0,0,0]}';
// Standard gamepad button number -> Xbox bit. 6 and 7 are the triggers. The
// Guide button is not sent: it opens menus on the host, over the game.
const PAD_BITS = {
  0: 0x1000, 1: 0x2000, 2: 0x4000, 3: 0x8000, 4: 0x0100, 5: 0x0200, 8: 0x0020, 9: 0x0010,
  10: 0x0040, 11: 0x0080, 12: 0x0001, 13: 0x0002, 14: 0x0004, 15: 0x0008,
};

const stick = (value) => Math.round(Math.max(-1, Math.min(1, value || 0)) * 32767);

/** One controller's state as a message for the host. */
export function padMessage(pad) {
  let bits = 0;
  for (const [index, bit] of Object.entries(PAD_BITS)) if (pad.buttons[index]?.pressed) bits |= bit;
  const trigger = (index) => Math.round((pad.buttons[index]?.value ?? 0) * 255);
  // Browsers count down as positive, Xbox controllers count up.
  const [lx, ly, rx, ry] = pad.axes;
  return JSON.stringify({ t: 'g', b: bits, l: trigger(6), r: trigger(7), s: [stick(lx), -stick(ly) || 0, stick(rx), -stick(ry) || 0] });
}

export const canPlay = () =>
  Boolean(window.RTCRtpReceiver?.getCapabilities?.('video')?.codecs.some((c) => /h264/i.test(c.mimeType)));

const wait = (ms, signal) =>
  new Promise((resolve) => {
    const timer = setTimeout(resolve, ms);
    signal.addEventListener('abort', () => { clearTimeout(timer); resolve(); }, { once: true });
  });

export class StreamClient {
  constructor({ session, fresh, onStream, onConnection, onHost, onStats, onError, onPad }) {
    this.id = session.session_id;
    this.config = {
      iceServers: session.ice_servers,
      iceTransportPolicy: session.ice_policy === 'relay' ? 'relay' : 'all',
      bundlePolicy: 'max-bundle',
    };
    this.fresh = fresh;
    this.on = { onStream, onConnection, onHost, onStats, onError, onPad };
    this.abort = new AbortController();
    this.held = { frames: 0, at: 0, received: 0, lost: 0, bytes: 0 };
    this.playing = false;
    this.pending = new Map();
    this.run();
    this.statsTimer = setInterval(() => this.measure(), STATS_MS);
  }

  close() {
    this.releaseAll();
    this.abort.abort();
    clearInterval(this.statsTimer);
    this.pc?.close();
  }

  // -------------------------------------------------------------- connection

  async run() {
    const { signal } = this.abort;
    let after = 0;
    if (!this.fresh) after = await this.requestRestart();
    while (!signal.aborted) {
      try {
        const inbox = await readSignals(this.id, after, signal);
        for (const message of inbox.signals) await this.receive(message);
        after = inbox.cursor;
      } catch (error) {
        if (signal.aborted) return;
        // A failed request has a status and is simply retried from the same
        // place. Anything else is this browser refusing the connection, which
        // would otherwise look like waiting forever.
        if (error.status === undefined && error.name !== 'TimeoutError') this.on.onError(`${error.name}: ${error.message}`);
      }
      await wait(this.pc?.connectionState === 'connected' ? SLOW_POLL_MS : FAST_POLL_MS, signal);
    }
  }

  async requestRestart() {
    while (!this.abort.signal.aborted) {
      try {
        return (await sendSignal(this.id, { kind: 'restart' }, this.abort.signal)).signal_id;
      } catch {
        await wait(1000, this.abort.signal);
      }
    }
    return 0;
  }

  async receive(message) {
    if (message.kind === 'offer') {
      if (message.sdp === this.offer) return; // The same one, delivered twice.
      this.offer = message.sdp;
      await this.answer(message.sdp);
    } else if (message.kind === 'candidate' && this.pc) {
      await this.pc.addIceCandidate({ candidate: message.candidate, sdpMLineIndex: message.sdp_mline_index });
    }
  }

  async answer(sdp) {
    this.pc?.close();
    const pc = new RTCPeerConnection(this.config);
    this.pc = pc;
    this.playing = false;
    this.held = { frames: 0, at: 0, received: 0, lost: 0, bytes: 0 };
    const stream = new MediaStream();
    pc.ontrack = ({ track, receiver }) => {
      // Show each frame as soon as it can be shown. The default buffer trades
      // delay for smoothness, which is right for video calls and not for games.
      if ('jitterBufferTarget' in receiver) receiver.jitterBufferTarget = 0;
      stream.addTrack(track);
      this.on.onStream(stream);
    };
    pc.onicecandidate = ({ candidate }) => {
      if (candidate?.candidate) {
        this.post({ kind: 'candidate', candidate: candidate.candidate, sdp_mline_index: candidate.sdpMLineIndex ?? 0 });
      }
    };
    pc.onconnectionstatechange = () => {
      if (pc === this.pc) this.on.onConnection(pc.connectionState);
    };
    pc.ondatachannel = ({ channel }) => {
      this.channel = channel;
      channel.onmessage = ({ data }) => this.fromHost(data);
    };
    await pc.setRemoteDescription({ type: 'offer', sdp });
    await pc.setLocalDescription(await pc.createAnswer());
    await this.post({ kind: 'answer', sdp: pc.localDescription.sdp });
  }

  async post(body) {
    for (let attempt = 0; attempt < 4 && !this.abort.signal.aborted; attempt += 1) {
      try {
        await sendSignal(this.id, body, this.abort.signal);
        return;
      } catch (error) {
        if (error.status >= 400 && error.status < 500) return;
        await wait(500 * (attempt + 1), this.abort.signal);
      }
    }
  }

  // ---------------------------------------------------------------- controls

  send(message) {
    if (this.channel?.readyState === 'open') this.channel.send(JSON.stringify(message));
  }

  releaseAll() {
    this.send({ t: 'up' });
    this.padSent = PAD_REST;
  }

  /** Called for every picture the browser draws, while this page is in front. */
  readPad() {
    // An empty slot is null, and some devices, such as wheels, have no known layout.
    const pads = [...(navigator.getGamepads?.() ?? [])].filter((pad) => pad?.connected);
    const pad = pads.find((entry) => entry.mapping === 'standard');
    const found = pad ? 'ready' : pads.length ? 'unknown' : null;
    if (found !== this.padFound) {
      this.padFound = found;
      this.on.onPad?.(found);
    }
    if (!document.hasFocus() || document.hidden) return;
    // Unplugged with a stick pushed counts as let go.
    const message = pad ? padMessage(pad) : PAD_REST;
    const now = performance.now();
    // One that is not at rest is repeated. The host lets go when that stops.
    const due = message !== PAD_REST && now - this.padAt > PAD_REPEAT_MS;
    if ((message === (this.padSent ?? PAD_REST) && !due) || this.channel?.readyState !== 'open') return;
    this.channel.send(message);
    this.padSent = message;
    this.padAt = now;
  }

  fromHost(data) {
    let message;
    try { message = JSON.parse(data); } catch { return; }
    if (message.t === 'host') this.on.onHost(message);
  }

  /** Sends input from `element`, a video. Returns a function that stops it. */
  attach(element) {
    const { signal } = this.abort;
    const local = new AbortController();
    const options = { signal: AbortSignal.any([signal, local.signal]) };
    const locked = () => document.pointerLockElement === element;
    const focused = () => document.activeElement === element;
    const wheel = { left: 0 };

    const key = (down) => (event) => {
      if (!focused()) return;
      event.preventDefault();
      if (!event.repeat) this.send({ t: 'k', c: event.code, d: down });
    };
    const point = (event) => {
      // The picture keeps its shape inside the element, so subtract the bars.
      const box = element.getBoundingClientRect();
      const scale = Math.min(box.width / element.videoWidth, box.height / element.videoHeight);
      const x = (event.clientX - box.left - (box.width - element.videoWidth * scale) / 2) / (element.videoWidth * scale);
      const y = (event.clientY - box.top - (box.height - element.videoHeight * scale) / 2) / (element.videoHeight * scale);
      if (x >= 0 && x <= 1 && y >= 0 && y <= 1) this.send({ t: 'p', x: +x.toFixed(5), y: +y.toFixed(5) });
    };
    const listen = (target, name, handler, extra) => target.addEventListener(name, handler, { ...options, ...extra });

    listen(element, 'keydown', key(1));
    listen(element, 'keyup', key(0));
    listen(element, 'mousemove', (event) => {
      if (locked()) {
        if (event.movementX || event.movementY) this.send({ t: 'm', x: event.movementX, y: event.movementY });
      } else point(event);
    });
    listen(element, 'mousedown', (event) => {
      element.focus();
      event.preventDefault();
      if (!locked()) point(event);
      this.send({ t: 'b', b: event.button, d: 1 });
    });
    // On the window: the button may be let go outside the picture.
    listen(window, 'mouseup', (event) => this.send({ t: 'b', b: event.button, d: 0 }));
    listen(element, 'wheel', (event) => {
      event.preventDefault();
      wheel.left += event.deltaMode === 0 ? event.deltaY / 100 : event.deltaY;
      const steps = Math.trunc(wheel.left);
      if (steps) {
        wheel.left -= steps;
        this.send({ t: 'w', y: -steps });
      }
    }, { passive: false });
    listen(element, 'contextmenu', (event) => event.preventDefault());
    // A key held while switching away never sends its release to this page.
    for (const [target, name] of [[element, 'blur'], [window, 'blur'], [document, 'visibilitychange'], [window, 'pagehide']]) {
      listen(target, name, () => this.releaseAll());
    }
    const readPad = () => {
      if (options.signal.aborted) return;
      this.readPad();
      requestAnimationFrame(readPad);
    };
    readPad();
    return () => { this.releaseAll(); local.abort(); };
  }

  // ------------------------------------------------------------- measurements

  async measure() {
    const pc = this.pc;
    if (!pc || pc.connectionState !== 'connected') {
      this.playing = false;
      return;
    }
    const report = await pc.getStats();
    const all = [...report.values()];
    const video = all.find((s) => s.type === 'inbound-rtp' && s.kind === 'video');
    const transport = all.find((s) => s.type === 'transport');
    const pair = report.get(transport?.selectedCandidatePairId) ?? all.find((s) => s.type === 'candidate-pair' && s.nominated);
    if (!video) return;
    const now = performance.now();
    const seconds = (now - this.held.at) / 1000;
    const frames = video.framesDecoded ?? 0;
    const received = video.packetsReceived ?? 0;
    const lost = Math.max(0, video.packetsLost ?? 0);
    const newFrames = frames - this.held.frames;
    const newLost = Math.max(0, lost - this.held.lost);
    const packets = received - this.held.received + newLost;
    // "Connected" is not enough to be billed for: pictures have to arrive.
    this.playing = newFrames > 0;
    const local = report.get(pair?.localCandidateId);
    const remote = report.get(pair?.remoteCandidateId);
    const relayed = local?.candidateType === 'relay' || remote?.candidateType === 'relay';
    const first = this.held.at === 0;
    const bytes = video.bytesReceived ?? 0;
    const stats = first ? null : {
      fps: +(newFrames / seconds).toFixed(1),
      bitrate_kbps: Math.round(((bytes - this.held.bytes) * 8) / 1000 / seconds),
      packet_loss_pct: packets > 0 ? +((newLost / packets) * 100).toFixed(2) : 0,
      rtt_ms: pair?.currentRoundTripTime == null ? null : +(pair.currentRoundTripTime * 1000).toFixed(1),
      jitter_ms: video.jitter == null ? null : +(video.jitter * 1000).toFixed(1),
      width: video.frameWidth ?? null,
      height: video.frameHeight ?? null,
      path: local ? (relayed ? 'relay' : 'direct') : null,
    };
    this.held = { frames, at: now, received, lost, bytes };
    if (stats) {
      this.stats = stats;
      this.on.onStats(stats);
    }
  }

  /**
   * Press-to-picture delay, for the stream test only: every press flips the
   * test picture's background, so this presses and times the change on screen.
   */
  async measureDelay(video, presses = 9) {
    if (!video.requestVideoFrameCallback) throw new Error('This browser cannot time video frames.');
    const canvas = document.createElement('canvas');
    canvas.width = canvas.height = 1;
    const context = canvas.getContext('2d', { willReadFrequently: true });
    const red = () => {
      context.drawImage(video, 8, 8, 1, 1, 0, 0, 1, 1);
      return context.getImageData(0, 0, 1, 1).data[0] > 140;
    };
    const samples = [];
    for (let n = 0; n < presses; n += 1) {
      const before = red();
      const pressed = performance.now();
      this.send({ t: 'k', c: 'Space', d: 1 });
      this.send({ t: 'k', c: 'Space', d: 0 });
      const shown = await new Promise((resolve) => {
        const look = (_now, frame) => {
          if (red() !== before) resolve(frame.expectedDisplayTime);
          else if (performance.now() - pressed > 2000) resolve(null);
          else video.requestVideoFrameCallback(look);
        };
        video.requestVideoFrameCallback(look);
      });
      if (shown !== null) samples.push(shown - pressed);
      // Uneven gaps, so presses do not always land at the same point of a frame.
      await wait(180 + 37 * (n % 4), this.abort.signal);
    }
    if (samples.length < presses / 2) throw new Error('The picture did not react to key presses.');
    samples.sort((a, b) => a - b);
    return +samples[Math.floor(samples.length / 2)].toFixed(1);
  }
}
