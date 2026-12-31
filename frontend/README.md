# ModelShip Frontend

Web console and landing experience for the **ModelShip** ML lifecycle and release governance platform. The Console connects dynamically to a live ModelShip Control Plane REST API via OpenAPI 3.x discovery (`/openapi.json`) and never substitutes mock or fabricated data.

## Technology Stack

- **Framework:** React 19, TypeScript, Vite 8
- **Routing & State:** React Router 7, TanStack React Query 5
- **Styling:** Tailwind CSS 4 (monochromatic charcoal palette with cyan accents), Geist & Gemunu Libre typography
- **Motion & Graphics:** Framer Motion, Recharts, Three.js, WebGPU / WGSL (`vgpu`) optical backlight and route transition layers
- **Testing:** Node.js test runner (`node:test` + `tsx`)

## Architecture

```text
src/
├── App.tsx                         # Top-level routes & QueryClient provider
├── layouts/ConsoleLayout.tsx       # Responsive sidebar, breadcrumbs, health & session controls
├── components/
│   ├── console/                    # Shared console UI, auth modal, route guard, error boundary
│   ├── glassyui/                   # Liquid distortion / optical glass primitives
│   └── originkit/                  # Landing page sections and interactive visuals
├── hooks/
│   ├── useConsoleEnvironment.tsx   # OpenAPI discovery, health probing, auth session lifecycle
│   └── useBackendCollection.ts     # Typed React Query hooks & scoped mutation invalidation
├── lib/
│   ├── rbac.ts                     # Role normalization (string & string[]) and permissions
│   ├── route-protection.ts         # Fail-closed route guard evaluator
│   └── console-query-keys.ts       # Deterministic query key builders
├── services/
│   ├── api-client.ts               # Auth refresh, origin-safe downloads, login builder, health probe
│   ├── api-config.ts               # Runtime API URL / OpenAPI / health path configuration
│   ├── auth-store.ts               # In-memory session store & token redaction
│   ├── openapi-discovery.ts        # OpenAPI 3.1 resolver ($ref, allOf, oneOf, anyOf, security)
│   └── ml-workflow-helpers.ts      # Comparisons, gate verdicts, artifact path sanitization
└── pages/console/                  # All Console workflow pages (zero placeholder routes)
```

## Feature Coverage

| Console Route | Feature Area | Backend Contract Behavior |
|---|---|---|
| `/console` | Overview | Aggregates live totals, deployments, monitoring series, and alerts |
| `/console/experiments` | Experiments & Runs | List, create, inspect experiment details, runs, metrics, and comparisons |
| `/console/models` | Model Registry | Catalog, versions, lineage, artifacts, and secure downloads |
| `/console/candidates` | Candidates & Gates | Candidate details, verification checklists, quality gates, and evaluation job polling |
| `/console/releases` | Releases | Create, verify, sign, approve, promote, export ONNX, revoke, and rollback auth |
| `/console/exports` | ONNX Exports | List exports, trigger ONNX export jobs, retry, and origin-safe artifact downloads |
| `/console/deployments` | Deployments | Package, start, stop, health checks, rollback, and links to playground/monitoring |
| `/console/rollbacks` | Rollbacks | Rollback history, Approver/Admin authorization, and confirmed execution |
| `/console/predictions` | Predictions | Searchable inference audit log and payload envelope inspector |
| `/console/monitoring` | Monitoring | Time-series telemetry charts, drift reports, evaluation metrics, deployment health |
| `/console/alerts` | Alerts | Acknowledge/resolve alerts with direct rollback navigation |
| `/console/jobs` | Background Jobs | Async job list, execution history, failure details, retry, and cancel |
| `/console/playground` | Playground | Live inference runner supporting JSON and `multipart/form-data` schemas |
| `/console/api-reference` | API Reference | Live OpenAPI 3.x explorer with confirmation dialogs for mutating requests |
| `/console/access` | Access & Governance | Active session, RBAC hierarchy matrix, user directory, and audit logs (`Admin` only) |
| `/console/settings` | Settings | Control Plane base URL, OpenAPI path, health path, and capability diagnostics |
| `/console/login` | Sign In | OpenAPI-schema-driven login supporting bearer tokens and HttpOnly cookie sessions |

Sections whose endpoints are absent from the connected backend's `/openapi.json` render an explicit unavailable state instead of fabricated data.

## Security Safeguards

- **In-memory tokens:** Access and refresh tokens stay strictly in JavaScript memory (never `localStorage` or `sessionStorage`).
- **External artifact origin safety:** `fetchArtifactBlob` never attaches `Authorization` headers or cookies to external/presigned storage URLs and restricts protocols to `http:` / `https:`.
- **Single-flight refresh:** Concurrent `401` responses share one refresh attempt; failed proactive or reactive refresh terminates cleanly without leaking unauthenticated calls.
- **401 vs 403 separation:** HTTP `401` expires the session; HTTP `403` preserves the authenticated session and surfaces a permission notice.
- **Fail-closed routes:** If a Control Plane URL is configured and OpenAPI discovery fails, protected routes block access with Retry / Sign In / Settings actions rather than bypassing auth.
- **RBAC:** Supports string and string-array role claims, selects the highest-ranked valid role without silent downgrades on token refresh, and restricts `canManageAccess` strictly to `Admin`.
- **Unauthenticated health checks:** Probes omit auth headers/cookies and validate response payloads rather than assuming HTTP `200` means healthy.
- **Strict path parameters:** Multi-parameter routes require exact named keys and reject empty or traversal (`..`) segments.
- **Redacted errors:** Bearer tokens, refresh tokens, passwords, and signed URL signatures are masked from surfaced error messages.

## Environment Variables

Copy `.env.example` to `.env.local` if configuring a default API target:

```bash
VITE_MODELSHIP_API_URL=http://localhost:8000
```

You can also configure or override the Control Plane URL, OpenAPI spec path (default `/openapi.json`), and fallback health path (default `/health`) at runtime from `/console/settings`.

## Development, Testing & Build

```bash
# Install dependencies
npm install

# Run development server on port 3000
npm run dev

# Type-check
npm run lint

# Run unit & security regression tests
npx tsx --test src/services/*.test.ts src/lib/*.test.ts src/engine/*.test.ts src/services/console-backlight/*.test.ts

# Production build
npm run build
```

## Connecting a Backend

Start your ModelShip Control Plane API with CORS enabled for your frontend origin (and `Access-Control-Allow-Credentials: true` if using HttpOnly cookie sessions). Open `/console/settings`, enter the base URL (e.g. `http://localhost:8000`), and click **Save & Connect**.

## Known Limitations

- **Live backend contract verification:** No backend repository or OpenAPI JSON fixture is included in this standalone frontend repository. Exact login request fields, HttpOnly cookie security schemes, export/job/audit paths, and health payload formats are resolved dynamically from the connected server's `/openapi.json` at runtime.
- **Cross-origin cookie-only login:** For cross-origin cookie-only authentication, the backend OpenAPI spec should declare a `securitySchemes` entry with `in: "cookie"` (or be served same-origin behind a reverse proxy) so the browser includes credentials during login.
- **Starter template packages:** `package.json` retains template dependencies (`@google/genai`, `dotenv`, `express`, `lil-gui`, `motion`) that are not imported by application code; they are left intact to avoid lockfile churn without regenerating `bun.lock`.
