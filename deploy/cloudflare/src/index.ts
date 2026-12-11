import { Container, getContainer } from "@cloudflare/containers";

export interface Env {
  D2C_OS_CONTAINER: DurableObjectNamespace<D2COSContainer>;
  AIB_CRON_SECRET: string;
  CLOUDFLARE_ACCOUNT_ID: string;
  AIB_R2_BUCKET: string;
  AIB_R2_PREFIX?: string;
  AIB_R2_ACCESS_KEY_ID: string;
  AIB_R2_SECRET_ACCESS_KEY: string;
  AIB_CLOUD_BRANDS?: string;
  AIB_DEFAULT_BRAND?: string;
  AIB_TICK_SEC?: string;
  AIB_CONSOLE_PASSWORD?: string;
  AIB_CONSOLE_PASSWORD_JSON?: string;
  AIB_BRAND_SECRETS_JSON?: string;
  AIB_MCP_OAUTH_JSON?: string;
  AIB_VAULT_KEY?: string;
  AIB_PUBLIC_ORIGIN?: string;
  AIB_EMBED_ORIGINS?: string;
  AIB_MCP_CLIENT_METADATA_URL?: string;
}

/**
 * Singleton D2C OS Cloud Container.
 * - Stays warm while you browse; scales cleanly to zero after 10 minutes idle.
 * - Restores DuckDB warehouses from Cloudflare R2 on cold boot and flushes back on SIGTERM / cron.
 */
export class D2COSContainer extends Container<Env> {
  defaultPort = 8767;
  sleepAfter = "10m";
  enableInternet = true;

  constructor(ctx: DurableObjectState<Record<string, unknown>>, env: Env) {
    super(ctx, env, {
      defaultPort: 8767,
      sleepAfter: "10m",
      enableInternet: true,
      envVars: {
        PORT: "8767",
        AIB_HOST: "0.0.0.0",
        AIB_CRON_SECRET: env.AIB_CRON_SECRET ?? "",
        CLOUDFLARE_ACCOUNT_ID: env.CLOUDFLARE_ACCOUNT_ID ?? "",
        AIB_R2_BUCKET: env.AIB_R2_BUCKET ?? "",
        AIB_R2_PREFIX: env.AIB_R2_PREFIX ?? "d2c-os",
        AIB_R2_ACCESS_KEY_ID: env.AIB_R2_ACCESS_KEY_ID ?? "",
        AIB_R2_SECRET_ACCESS_KEY: env.AIB_R2_SECRET_ACCESS_KEY ?? "",
        AIB_CLOUD_BRANDS: env.AIB_CLOUD_BRANDS ?? "",
        AIB_DEFAULT_BRAND: env.AIB_DEFAULT_BRAND ?? "",
        AIB_TICK_SEC: env.AIB_TICK_SEC ?? "60",
        AIB_CONSOLE_PASSWORD: env.AIB_CONSOLE_PASSWORD ?? "",
        AIB_CONSOLE_PASSWORD_JSON: env.AIB_CONSOLE_PASSWORD_JSON ?? "",
        AIB_BRAND_SECRETS_JSON: env.AIB_BRAND_SECRETS_JSON ?? "",
        AIB_MCP_OAUTH_JSON: env.AIB_MCP_OAUTH_JSON ?? "",
        AIB_VAULT_KEY: env.AIB_VAULT_KEY ?? "",
        AIB_PUBLIC_ORIGIN: env.AIB_PUBLIC_ORIGIN ?? "",
        AIB_EMBED_ORIGINS: env.AIB_EMBED_ORIGINS ?? "",
        AIB_MCP_CLIENT_METADATA_URL: env.AIB_MCP_CLIENT_METADATA_URL ?? "",
      },
    });
  }

  async diag(): Promise<Record<string, unknown>> {
    const lens: Record<string, number> = {};
    for (const [k, v] of Object.entries(this.envVars ?? {})) {
      lens[k] = typeof v === "string" ? v.length : 0;
    }
    return {
      running: Boolean(this.ctx.container?.running),
      state: await this.getState(),
      env_lengths: lens,
    };
  }

  async hardRestart(): Promise<Record<string, unknown>> {
    const before = Boolean(this.ctx.container?.running);
    try {
      await this.stop("SIGKILL");
    } catch {
      // ignore if already stopped
    }
    try {
      await this.destroy();
    } catch {
      // ignore if already destroyed
    }
    return { before, after: Boolean(this.ctx.container?.running), state: await this.getState() };
  }

  override async fetch(request: Request): Promise<Response> {
    await this.startAndWaitForPorts({
      ports: [this.defaultPort],
      cancellationOptions: { portReadyTimeoutMS: 90_000 },
      startOptions: { envVars: this.envVars },
    });
    return super.fetch(request);
  }
}

function secretMatches(provided: string | null, expected: string | undefined): boolean {
  if (!provided || !expected) return false;
  const a = provided.trim();
  const b = expected.trim();
  if (a.length !== b.length || a.length === 0) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i++) {
    diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  }
  return diff === 0;
}

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    const url = new URL(request.url);
    if (url.pathname === "/oauth/mcp-client.json" && (request.method === "GET" || request.method === "HEAD")) {
      const origin = (env.AIB_PUBLIC_ORIGIN || "").trim().replace(/\/+$/, "") || url.origin;
      const doc = {
        client_id: `${origin}/oauth/mcp-client.json`,
        client_name: "AI Blocks D2C OS",
        client_uri: origin,
        redirect_uris: [
          `${origin}/oauth/mcp/callback`,
          "http://127.0.0.1:8791/oauth/callback",
        ],
        grant_types: ["authorization_code", "refresh_token"],
        response_types: ["code"],
        token_endpoint_auth_method: "none",
      };
      return new Response(request.method === "HEAD" ? null : JSON.stringify(doc, null, 2), {
        status: 200,
        headers: {
          "Content-Type": "application/json; charset=utf-8",
          "Cache-Control": "public, max-age=300",
        },
      });
    }
    const container = getContainer(env.D2C_OS_CONTAINER, "primary");
    if (url.pathname === "/api/cloud/worker-diag" && request.method === "GET") {
      if (!secretMatches(request.headers.get("X-Cloud-Cron-Secret"), env.AIB_CRON_SECRET)) {
        return new Response(JSON.stringify({ error: "Invalid or unconfigured cloud cron secret." }), {
          status: 403,
          headers: { "Content-Type": "application/json" },
        });
      }
      return new Response(JSON.stringify(await container.diag()), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    }
    if (url.pathname === "/api/cloud/restart" && request.method === "POST") {
      if (!secretMatches(request.headers.get("X-Cloud-Cron-Secret"), env.AIB_CRON_SECRET)) {
        return new Response(JSON.stringify({ error: "Invalid or unconfigured cloud cron secret." }), {
          status: 403,
          headers: { "Content-Type": "application/json" },
        });
      }
      const res = await container.hardRestart();
      return new Response(JSON.stringify({ ok: true, ...res }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    }
    return container.fetch(request);
  },

  async scheduled(controller: ScheduledController, env: Env, ctx: ExecutionContext): Promise<void> {
    const mode = controller.cron === "30 0 * * *" ? "nightly" : "refresh";
    const container = getContainer(env.D2C_OS_CONTAINER, "primary");
    ctx.waitUntil(
      container.fetch(
        new Request("https://internal.d2c-os/api/cloud/cron", {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "X-Cloud-Cron-Secret": env.AIB_CRON_SECRET,
          },
          body: JSON.stringify({ mode }),
        })
      )
    );
  },
};
