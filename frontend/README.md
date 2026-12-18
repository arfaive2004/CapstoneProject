# Farming Assist — frontend

React 19 + TypeScript single-page app built with Vite. See the [main README](../README.md) for the full project.

```bash
npm install
npm run dev      # http://localhost:5173 (forwards /api and /uploads to the backend on :8000)
npm run build    # type-check and production build into dist/
npm run lint     # oxlint
```

- `src/pages/` — Dashboard, Drone Studio, Farm Khata, Mandi & Weather, sign-in
- `src/components/` — layout (sidebar, navbar), GDD gauge, drone radar
- `src/context/` — auth, theme and language
- `src/i18n/translations.ts` — six Indian languages
- `src/services/api.ts` — typed API client with JWT refresh
- `src/styles/` — design tokens, glass surfaces, responsive layout
