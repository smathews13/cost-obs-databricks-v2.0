# cost-obs frontend

React 19, TypeScript, Vite, Tailwind CSS, Recharts, and TanStack Query.

Use the repository's [local development guide](../../docs/LOCAL_DEVELOPMENT.md)
for backend/frontend setup and authentication boundaries.

From this directory:

```bash
npm ci
npm run dev
npm run lint
npm run test
npm run build
```

`npm run build` writes the deployable artifact to `../static`. Commit that
artifact when source changes affect the customer UI. Customer DAB deployment
serves the committed artifact and does not run a frontend build.
