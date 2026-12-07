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

  override get envVars(): Record<string, string> {
    return {
      PORT: "8767",
      AIB_HOST: "0.0.0.0",
      AIB_CRON_SECRET: this.env.AIB_CRON_SECRET ?? "",
      CLOUDFLARE_ACCOUNT_ID: this.env.CLOUDFLARE_ACCOUNT_ID ?? "",
      AIB_R2_BUCKET: this.env.AIB_R2_BUCKET ?? "",
      AIB_R2_PREFIX: this.env.AIB_R2_PREFIX ?? "d2c-os",
      AIB_R2_ACCESS_KEY_ID: this.env.AIB_R2_ACCESS_KEY_ID ?? "",
      AIB_R2_SECRET_ACCESS_KEY: this.env.AIB_R2_SECRET_ACCESS_KEY ?? "",
      AIB_CLOUD_BRANDS: this.env.AIB_CLOUD_BRANDS ?? "",
      AIB_DEFAULT_BRAND: this.env.AIB_DEFAULT_BRAND ?? "",
      AIB_TICK_SEC: this.env.AIB_TICK_SEC ?? "60",
    };
  }
}

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    const container = getContainer(env.D2C_OS_CONTAINER, "primary");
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
