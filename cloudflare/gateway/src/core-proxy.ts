import { WorkerEntrypoint } from "cloudflare:workers";

import { proxyToCore } from "./core-proxy-handler";
import type { Env, GatewayAuthProps } from "./types";

export class CoreMcpProxy extends WorkerEntrypoint<Env, GatewayAuthProps> {
  async fetch(request: Request): Promise<Response> {
    return proxyToCore(request, this.env, this.ctx.props);
  }
}
