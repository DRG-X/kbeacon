import createClient, { type ClientOptions } from "openapi-fetch";

import type { paths } from "./generated/api.js";

export function createApiClient(options: ClientOptions = {}) {
  return createClient<paths>(options);
}
