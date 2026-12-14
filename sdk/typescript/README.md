# @kline/divine-sdk (TypeScript)

[![M8ven Live Monitored](https://m8ven.ai/badge/mcp/kline-divine-1du7t4)](https://m8ven.ai/mcp/kline-divine-1du7t4)

Official TypeScript SDK for [Divine](https://divine.dev). Dependency-free,
`fetch`-based, works in Node ≥18 and the browser.

```bash
npm install @kline/divine-sdk
```

```ts
import { DivineClient } from "@kline/divine-sdk";

const client = new DivineClient({
  baseUrl: "https://divine.example",
  token: process.env.DIVINE_TOKEN,
  workspaceId: "ws_1",
});

const cases = await client.listCases();
const run = await client.createRun({ projectId: "prj_1", name: "smoke", caseIds: [cases[0]!.id] });
const final = await client.waitForRun(run.id);
console.log(final.status);
```

Tracks the OpenAPI schema at `/openapi.json`. Licensed Apache-2.0.
