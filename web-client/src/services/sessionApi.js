// Live sessions and billing, for the signed-in customer.

import { ORCHESTRATOR_URL } from './api';
import { authRequest, storedToken } from './authApi';

const BASE_URL = `${ORCHESTRATOR_URL}/v1`;
const TIMEOUT_MS = 20_000;

function request(path, { signal, ...options } = {}) {
  const timeout = AbortSignal.timeout(TIMEOUT_MS);
  return authRequest(path, {
    ...options,
    baseUrl: BASE_URL,
    token: storedToken(),
    signal: signal ? AbortSignal.any([signal, timeout]) : timeout,
  });
}

const get = (path, signal) => request(path, { method: 'GET', signal });

// Sessions whose first connection has not been used up by this page. Anything
// else, such as a reload, has to ask the host for a fresh one.
const unused = new Set();

export const listTitles = (signal) => get('/session-titles', signal);
export const listSessions = (signal) => get('/sessions', signal);
export const getSession = (id, signal) => get(`/sessions/${id}`, signal);
export const endSession = (id) => request(`/sessions/${id}`, { method: 'DELETE' });
export const pingSession = (id, body, signal) => request(`/sessions/${id}/ping`, { body, signal });
export const sendSignal = (id, body, signal) => request(`/sessions/${id}/signals`, { body, signal });
export const readSignals = (id, after, signal) => get(`/sessions/${id}/signals?after=${after}`, signal);
export const fetchStatement = (signal) => get('/billing/statement', signal);

export async function createSession(titleId, maxMinutes) {
  const session = await request('/sessions', { body: { title_id: titleId, max_minutes: maxMinutes } });
  unused.add(session.session_id);
  return session;
}

/** True the first time only, and only in the page that created the session. */
export const takeFirstConnection = (id) => unused.delete(id);

export const isOver = (session) => session.state === 'ended';

const REASONS = {
  player_ended: 'You ended the session.',
  time_limit: 'The time you chose ran out.',
  no_host_available: 'No machine was free. You were not charged.',
  could_not_connect: 'The connection could not be made. You were not charged.',
  player_left: 'This page was closed or lost its connection.',
  stream_lost: 'The host lost its connection.',
  stream_failed: 'The stream stopped working on the host.',
  host_lost: 'The host went offline.',
  host_stopped: 'The host closed the session.',
  host_error: 'Something went wrong on the host.',
  application_closed: 'The application was closed.',
  not_installed: 'The host no longer has this title installed.',
  could_not_start: 'The application did not start on the host.',
  no_window: 'The application did not open a window on the host.',
  too_many_restarts: 'The connection was restarted too many times.',
};

export const endReason = (reason) => REASONS[reason] ?? 'The session is over.';

/** Whole micro-dollars to text. Small amounts keep the digits that matter. */
export function formatMoney(micros) {
  const value = Math.abs(micros) / 1_000_000;
  const digits = value > 0 && value < 0.01 ? 6 : value < 1 && Math.round(value * 100) !== value * 100 ? 4 : 2;
  return `${micros < 0 ? '−' : ''}$${value.toFixed(digits)}`;
}

export function formatDuration(seconds) {
  const s = Math.max(0, Math.floor(seconds));
  const clock = [Math.floor(s / 60) % 60, s % 60].map((n) => String(n).padStart(2, '0')).join(':');
  return s >= 3600 ? `${Math.floor(s / 3600)}:${clock}` : clock;
}
