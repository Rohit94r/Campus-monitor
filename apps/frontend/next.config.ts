import type { NextConfig } from "next";

// In compose, Caddy routes /api/v1/* straight to the backend; this rewrite is a fallback for
// `next dev` / direct access. NOTE: rewrites are evaluated at BUILD time and baked into the output,
// so BACKEND_INTERNAL_URL must be set when building (Dockerfile ARG, default http://backend:8000,
// the compose service name). Changing it at container runtime has no effect.
const backend = process.env.BACKEND_INTERNAL_URL || process.env.BACKEND_URL || "http://localhost:8000";

const nextConfig: NextConfig = {
  turbopack: { root: __dirname },
  outputFileTracingRoot: __dirname,
  output: "standalone",
  poweredByHeader: false,
  reactStrictMode: true,
  async rewrites() {
    return [{ source: "/api/v1/:path*", destination: `${backend}/api/v1/:path*` }];
  },
  async headers() {
    return [
      {
        source: "/(.*)",
        headers: [
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "Referrer-Policy", value: "same-origin" },
          { key: "Permissions-Policy", value: "camera=(self), microphone=()" },
        ],
      },
      { source: "/sw.js", headers: [{ key: "Cache-Control", value: "no-cache" }] },
    ];
  },
};

export default nextConfig;
