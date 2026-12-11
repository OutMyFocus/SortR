// Talks to the SortR website (the same API its pages use). The login cookie is kept by
// Android itself, so once logged in every call below is the owner's.

import type { SortStatus } from './logic';

export class SortrError extends Error {
  status: number;
  login: boolean;
  constructor(message: string, status = 0, login = false) {
    super(message);
    this.status = status;
    this.login = login;
  }
}

export class Sortr {
  constructor(public server: string) {}

  private async call<T = any>(path: string, body?: object, timeoutMs = 10000): Promise<T> {
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), timeoutMs);
    let res: Response;
    try {
      res = await fetch(this.server + path, {
        method: body ? 'POST' : 'GET',
        headers: body ? { 'Content-Type': 'application/json' } : undefined,
        body: body ? JSON.stringify(body) : undefined,
        credentials: 'include',
        signal: ctrl.signal,
      });
    } catch (e) {
      throw new SortrError('No answer from ' + this.server.replace(/^https?:\/\//, '') + '. Is the Wi-Fi on?');
    } finally {
      clearTimeout(timer);
    }
    let data: any = null;
    try {
      data = await res.json();
    } catch {
      // a page instead of JSON: usually the login page
    }
    if (res.status === 401 || data?.login) throw new SortrError('Log in first', 401, true);
    if (!res.ok) throw new SortrError(data?.error || `SortR answered ${res.status}`, res.status);
    return data as T;
  }

  login(username: string, password: string) {
    return this.call('/api/login', { username, password });
  }
  logout() {
    return this.call('/api/logout', {});
  }
  me() {
    return this.call('/api/me');
  }

  sortStatus() {
    return this.call<SortStatus>('/api/machine/sort');
  }
  startSorting() {
    return this.call<SortStatus>('/api/machine/sort', {}, 20000);
  }
  stopSorting() {
    return this.call<SortStatus>('/api/machine/sort/stop', {});
  }
  /** For a card waiting on the bed: retry (look again / carry on), fallback (unread bin) or stop. */
  decide(action: 'retry' | 'fallback' | 'stop') {
    return this.call<SortStatus>('/api/machine/sort/decide', { action });
  }
  homeMachine() {
    return this.call('/api/machine/home', {}, 20000);
  }

  health() {
    return this.call('/api/machine/health', undefined, 15000);
  }
  home() {
    return this.call('/api/home', undefined, 20000);
  }

  /** The live camera, as SortR's Scan page shows it. */
  get streamUrl() {
    return this.server + '/stream.mjpg';
  }
}
