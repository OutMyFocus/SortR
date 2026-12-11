// SortR Panel: a control panel for the card sorter, made for a Fire tablet propped next
// to the machine. It logs in to the SortR website once, then shows the sort run, the live
// camera and the collection, with big buttons to start, stop and answer the machine.

import AsyncStorage from '@react-native-async-storage/async-storage';
import { useKeepAwake } from 'expo-keep-awake';
import { StatusBar } from 'expo-status-bar';
import { useCallback, useEffect, useRef, useState } from 'react';
import {
  ActivityIndicator,
  KeyboardAvoidingView,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  Vibration,
  View,
  useWindowDimensions,
} from 'react-native';
import { WebView } from 'react-native-webview';

import { Sortr, SortrError } from './src/api';
import {
  SortStatus,
  Tone,
  alertKey,
  cardsSorted,
  cleanServer,
  countRows,
  headline,
  healthSummary,
  money,
  runTime,
} from './src/logic';

const DEFAULT_SERVER = 'https://mtg.outmyfocus.com';
const KEY_SERVER = 'server';
const KEY_USER = 'username';
const FAST_MS = 2000; // the sort run
const SLOW_MS = 30000; // health and the collection

const C = {
  bg: '#0f172a',
  card: '#1e293b',
  line: '#334155',
  text: '#f1f5f9',
  dim: '#94a3b8',
  green: '#16a34a',
  red: '#dc2626',
  amber: '#d97706',
  blue: '#2563eb',
};
const TONE: Record<Tone, string> = { idle: C.line, good: C.green, warn: C.amber, bad: C.red };

export default function App() {
  useKeepAwake(); // the screen stays on while the panel is open
  const [ready, setReady] = useState(false);
  const [server, setServer] = useState(DEFAULT_SERVER);
  const [username, setUsername] = useState('');
  const [loggedIn, setLoggedIn] = useState(false);

  useEffect(() => {
    (async () => {
      const [s, u] = await Promise.all([AsyncStorage.getItem(KEY_SERVER), AsyncStorage.getItem(KEY_USER)]);
      if (s) setServer(s);
      if (u) setUsername(u);
      // the login cookie may still be good from last time
      try {
        const me = await new Sortr(s || DEFAULT_SERVER).me();
        setLoggedIn(!me?.accounts || !!me?.me);
      } catch {
        setLoggedIn(false);
      }
      setReady(true);
    })();
  }, []);

  if (!ready) {
    return (
      <View style={[styles.screen, styles.center]}>
        <StatusBar hidden />
        <ActivityIndicator size="large" color={C.text} />
      </View>
    );
  }
  if (!loggedIn) {
    return (
      <LoginScreen
        server={server}
        username={username}
        onDone={async (s, u) => {
          await AsyncStorage.multiSet([[KEY_SERVER, s], [KEY_USER, u]]);
          setServer(s);
          setUsername(u);
          setLoggedIn(true);
        }}
      />
    );
  }
  return <Panel api={new Sortr(server)} onLogout={() => setLoggedIn(false)} />;
}

// --- Logging in ---------------------------------------------------------------------------

function LoginScreen(props: { server: string; username: string; onDone: (server: string, user: string) => void }) {
  const [server, setServer] = useState(props.server);
  const [user, setUser] = useState(props.username);
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const go = async () => {
    const s = cleanServer(server);
    if (!s) return setError('Type the website, like mtg.outmyfocus.com');
    setBusy(true);
    setError('');
    try {
      await new Sortr(s).login(user.trim().toLowerCase(), password);
      props.onDone(s, user.trim().toLowerCase());
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <KeyboardAvoidingView style={[styles.screen, styles.center]} behavior="height">
      <StatusBar hidden />
      <View style={styles.loginBox}>
        <Text style={styles.brand}>SortR Panel</Text>
        <Text style={styles.label}>Website</Text>
        <TextInput
          style={styles.input}
          value={server}
          onChangeText={setServer}
          autoCapitalize="none"
          autoCorrect={false}
          keyboardType="url"
        />
        <Text style={styles.label}>Username</Text>
        <TextInput style={styles.input} value={user} onChangeText={setUser} autoCapitalize="none" autoCorrect={false} />
        <Text style={styles.label}>Password</Text>
        <TextInput
          style={styles.input}
          value={password}
          onChangeText={setPassword}
          secureTextEntry
          onSubmitEditing={go}
        />
        {error ? <Text style={styles.error}>{error}</Text> : null}
        <Big label={busy ? 'Logging in…' : 'Log in'} color={C.blue} onPress={go} disabled={busy} />
      </View>
    </KeyboardAvoidingView>
  );
}

// --- The panel ----------------------------------------------------------------------------

function Panel({ api, onLogout }: { api: Sortr; onLogout: () => void }) {
  const { width } = useWindowDimensions();
  const wide = width >= 800;
  const [status, setStatus] = useState<SortStatus | null>(null);
  const [offline, setOffline] = useState<string | null>(null);
  const [health, setHealth] = useState<any>(null);
  const [home, setHome] = useState<any>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [message, setMessage] = useState('');
  const [camera, setCamera] = useState(true);
  const lastAlert = useRef<string | null>(null);

  const handle = useCallback(
    (e: unknown) => {
      if (e instanceof SortrError && e.login) return onLogout();
      return e instanceof Error ? e.message : String(e);
    },
    [onLogout],
  );

  const refreshRun = useCallback(async () => {
    try {
      const s = await api.sortStatus();
      setStatus(s);
      setOffline(null);
      const key = alertKey(s);
      if (key && key !== lastAlert.current) Vibration.vibrate([0, 400, 200, 400]);
      lastAlert.current = key;
    } catch (e) {
      if (e instanceof SortrError && e.status >= 500) {
        setStatus({ error: e.message }); // SortR is up but the Pi isn't
        setOffline(null);
      } else {
        const msg = handle(e);
        if (msg) setOffline(msg);
      }
    }
  }, [api, handle]);

  const refreshSlow = useCallback(async () => {
    const [h, c] = await Promise.allSettled([api.health(), api.home()]);
    if (h.status === 'fulfilled') setHealth(h.value);
    if (c.status === 'fulfilled') setHome(c.value);
  }, [api]);

  useEffect(() => {
    refreshRun();
    refreshSlow();
    const a = setInterval(refreshRun, FAST_MS);
    const b = setInterval(refreshSlow, SLOW_MS);
    return () => {
      clearInterval(a);
      clearInterval(b);
    };
  }, [refreshRun, refreshSlow]);

  const press = (name: string, action: () => Promise<unknown>) => async () => {
    setBusy(name);
    setMessage('');
    try {
      await action();
      await refreshRun();
    } catch (e) {
      const msg = handle(e);
      if (msg) setMessage(msg);
    } finally {
      setBusy(null);
    }
  };

  const head = headline(status, offline);
  const running = !!status?.running;
  const waiting = status?.waiting;
  const hs = healthSummary(health);
  const col = home?.collection;

  const controls = (
    <View style={styles.col}>
      <View style={[styles.status, { borderColor: TONE[head.tone] }]}>
        <Text style={[styles.statusTitle, { color: head.tone === 'idle' ? C.text : TONE[head.tone] }]}>{head.title}</Text>
        {head.detail ? <Text style={styles.statusDetail}>{head.detail}</Text> : null}
        {running && status?.started_at ? (
          <Text style={styles.dim}>
            Running {runTime(status.started_at)} · {money(status.value)} saved
          </Text>
        ) : null}
      </View>

      {status?.warning && !waiting ? <Text style={styles.warning}>{status.warning}</Text> : null}

      {waiting ? (
        <View style={styles.row}>
          <Big
            label={waiting.kind === 'full' ? 'Carry on' : 'Look again'}
            color={C.blue}
            onPress={press('retry', () => api.decide('retry'))}
            disabled={!!busy}
          />
          <Big label="Unread bin" color={C.amber} onPress={press('fallback', () => api.decide('fallback'))} disabled={!!busy} />
          <Big label="Stop" color={C.red} onPress={press('stop', () => api.decide('stop'))} disabled={!!busy} />
        </View>
      ) : (
        <View style={styles.row}>
          {running ? (
            <Big label={busy === 'stop' ? 'Stopping…' : 'Stop'} color={C.red} onPress={press('stop', () => api.stopSorting())} disabled={!!busy} />
          ) : (
            <Big
              label={busy === 'start' ? 'Starting…' : 'Start sorting'}
              color={C.green}
              onPress={press('start', () => api.startSorting())}
              disabled={!!busy || !!offline}
            />
          )}
          <Big label="Home" color={C.line} onPress={press('home', () => api.homeMachine())} disabled={!!busy || running} />
        </View>
      )}
      {message ? <Text style={styles.error}>{message}</Text> : null}

      <View style={styles.box}>
        <Text style={styles.boxTitle}>This run · {cardsSorted(status)} cards</Text>
        <View style={styles.counts}>
          {countRows(status).map(r => (
            <View key={r.label} style={styles.count}>
              <Text style={styles.countN}>{r.n}</Text>
              <Text style={styles.dim}>{r.label}</Text>
            </View>
          ))}
        </View>
        {(status?.tally || []).map(t => (
          <Text key={t.bin} style={styles.line}>
            Bin {t.bin} {t.label && t.label !== `Bin ${t.bin}` ? `(${t.label})` : ''}: {t.cards}
          </Text>
        ))}
      </View>
    </View>
  );

  const side = (
    <View style={styles.col}>
      <View style={styles.cameraBox}>
        {camera ? (
          <WebView
            style={styles.camera}
            originWhitelist={['*']}
            thirdPartyCookiesEnabled
            sharedCookiesEnabled
            scrollEnabled={false}
            source={{
              baseUrl: api.server,
              html:
                '<html><body style="margin:0;background:#000;display:flex;align-items:center;justify-content:center;height:100vh">' +
                `<img src="${api.streamUrl}" style="max-width:100%;max-height:100%" ` +
                'onerror="this.replaceWith(Object.assign(document.createElement(\'p\'),{textContent:\'No camera picture\',style:\'color:#94a3b8;font:16px sans-serif\'}))">' +
                '</body></html>',
            }}
          />
        ) : (
          <View style={[styles.camera, styles.center]}>
            <Text style={styles.dim}>Camera off</Text>
          </View>
        )}
        <Pressable onPress={() => setCamera(c => !c)} style={styles.small}>
          <Text style={styles.smallText}>{camera ? 'Hide camera' : 'Show camera'}</Text>
        </Pressable>
      </View>

      <View style={styles.box}>
        <Text style={styles.boxTitle}>Machine health · {hs.overall}</Text>
        {hs.lines.length ? hs.lines.map((l, i) => <Text key={i} style={styles.line}>{l}</Text>) : <Text style={styles.dim}>No problems reported</Text>}
      </View>

      {col ? (
        <View style={styles.box}>
          <Text style={styles.boxTitle}>Collection</Text>
          <Text style={styles.line}>
            {col.cards} cards · {col.unique} unique · {money(col.value)}
          </Text>
        </View>
      ) : null}

      <Pressable onPress={async () => { try { await api.logout(); } catch {} onLogout(); }} style={styles.small}>
        <Text style={styles.smallText}>Log out</Text>
      </Pressable>
    </View>
  );

  return (
    <View style={styles.screen}>
      <StatusBar hidden />
      <ScrollView contentContainerStyle={[styles.panel, wide && styles.panelWide]}>
        {controls}
        {side}
      </ScrollView>
    </View>
  );
}

function Big(props: { label: string; color: string; onPress: () => void; disabled?: boolean }) {
  return (
    <Pressable
      onPress={props.onPress}
      disabled={props.disabled}
      style={({ pressed }) => [styles.big, { backgroundColor: props.color, opacity: props.disabled ? 0.45 : pressed ? 0.75 : 1 }]}
    >
      <Text style={styles.bigText}>{props.label}</Text>
    </Pressable>
  );
}

const styles = StyleSheet.create({
  screen: { flex: 1, backgroundColor: C.bg },
  center: { alignItems: 'center', justifyContent: 'center' },
  panel: { padding: 16, gap: 16 },
  panelWide: { flexDirection: 'row' },
  col: { flex: 1, gap: 14 },
  row: { flexDirection: 'row', gap: 12 },
  status: { borderWidth: 4, borderRadius: 18, padding: 18, backgroundColor: C.card },
  statusTitle: { fontSize: 40, fontWeight: '800' },
  statusDetail: { color: C.text, fontSize: 20, marginTop: 6 },
  warning: { color: '#fde68a', backgroundColor: '#78350f', padding: 12, borderRadius: 12, fontSize: 18 },
  big: { flex: 1, minHeight: 90, borderRadius: 18, alignItems: 'center', justifyContent: 'center', paddingHorizontal: 8 },
  bigText: { color: 'white', fontSize: 26, fontWeight: '800', textAlign: 'center' },
  box: { backgroundColor: C.card, borderRadius: 16, padding: 16, gap: 6 },
  boxTitle: { color: C.text, fontSize: 20, fontWeight: '700', marginBottom: 4 },
  counts: { flexDirection: 'row', justifyContent: 'space-between', marginBottom: 6 },
  count: { alignItems: 'center', flex: 1 },
  countN: { color: C.text, fontSize: 34, fontWeight: '800' },
  line: { color: C.text, fontSize: 17 },
  dim: { color: C.dim, fontSize: 16 },
  cameraBox: { backgroundColor: C.card, borderRadius: 16, overflow: 'hidden' },
  camera: { height: 300, backgroundColor: '#000' },
  small: { padding: 10, alignSelf: 'flex-start' },
  smallText: { color: C.dim, fontSize: 16, textDecorationLine: 'underline' },
  error: { color: '#fca5a5', fontSize: 17 },
  loginBox: { width: 420, maxWidth: '92%', gap: 8 },
  brand: { color: C.text, fontSize: 36, fontWeight: '800', marginBottom: 12, textAlign: 'center' },
  label: { color: C.dim, fontSize: 16 },
  input: { backgroundColor: C.card, color: C.text, fontSize: 20, borderRadius: 10, padding: 12, borderWidth: 1, borderColor: C.line },
});
