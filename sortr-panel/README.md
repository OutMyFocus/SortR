# SortR Panel

A React Native (Expo) control panel for the card sorter, made for an Amazon Fire tablet
propped next to the machine. It logs in to the SortR website and talks to the same API
the website's pages use.

## Features

- Big status box: Ready, Sorting, A card needs you, A bin is full, Stopped, or Pi offline
- Big buttons: Start sorting, Stop, Home the machine
- When a card waits on the bed: Look again / Carry on, Unread bin, Stop
- The tablet buzzes once when the machine needs you
- This run's results (saved, unsure, unread, jams) and cards per bin
- Live camera from the sorter (can be hidden)
- Machine health (Pi temperature and the top problems) and the collection's size and value
- The screen stays on while the panel is open; works upright or sideways

## How it talks to SortR

| What | Call |
| --- | --- |
| Log in / out | `POST /api/login`, `POST /api/logout`, `GET /api/me` |
| Sort run | `GET /api/machine/sort` every 2 s, `POST /api/machine/sort`, `POST /api/machine/sort/stop`, `POST /api/machine/sort/decide` |
| Home the machine | `POST /api/machine/home` |
| Health and collection | `GET /api/machine/health`, `GET /api/home` every 30 s |
| Camera | `/stream.mjpg` in a web view |

The login cookie is kept by Android, so you log in once.

## Installation

The APK is built by GitHub Actions (`.github/workflows/sortr-panel-apk.yml`) whenever
`sortr-panel/` changes: open the run and download **sortr-panel-apk**.

On the Fire tablet: Settings > Security & Privacy > Apps from Unknown Sources > allow
Silk (or Files), then open the APK and tap Install. Needs Fire OS 6 or newer (Android 7+).

## Development

```bash
cd sortr-panel
npm install
npm test            # the panel's logic (Node's test runner)
npm run typecheck
npx expo start      # try it in Expo Go on a phone
```

Source: `App.tsx` (screens), `src/api.ts` (the SortR calls), `src/logic.ts` (what the
panel shows, tested in `src/logic.test.ts`).

## Future improvements

- Pick which bins' counts to show, and the sort speed, from the panel
- A notification when the tablet is asleep or the panel is in the background
- Lights on / off button
