# Bludai Web UI

React + Vite frontend for Bludai v2 multi-agent streaming, live Fleet Graph inspection, Telemetry drawer, and human-in-the-loop terminal approval controls.

## Structure

```text
web-ui/
├── public/          # Static public assets
├── src/
│   ├── components/  # UI views, modals, trace visualizers, and Radix/React Aria primitives
│   └── utils/       # Trace parser and DOM helpers
└── tests/           # Offline unit and Playwright E2E suites
```

## Commands

```powershell
npm run dev
npm run lint
npm run build
node tests/thinkingParser.test.mjs
node tests/e2e_phase4.mjs
```
