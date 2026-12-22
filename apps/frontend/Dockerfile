# syntax=docker/dockerfile:1
FROM node:26.15-alpine3.25 AS base
ENV NEXT_TELEMETRY_DISABLED=1
RUN npm install -g pnpm@10 --no-fund --no-audit

FROM base AS deps
WORKDIR /app
COPY package.json pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile

FROM base AS build
WORKDIR /app
ARG NEXT_PUBLIC_API_BASE_URL=""
ARG NEXT_PUBLIC_COLLEGE_NAME="Demo College"
ARG NEXT_PUBLIC_COLLEGE_LOGO_URL=""
# next.config.ts rewrites are resolved at BUILD time (baked into routes-manifest); runtime env is ignored.
ARG BACKEND_INTERNAL_URL="http://backend:8000"
ENV BACKEND_INTERNAL_URL=$BACKEND_INTERNAL_URL \
    NEXT_PUBLIC_API_BASE_URL=$NEXT_PUBLIC_API_BASE_URL \
    NEXT_PUBLIC_COLLEGE_NAME=$NEXT_PUBLIC_COLLEGE_NAME \
    NEXT_PUBLIC_COLLEGE_LOGO_URL=$NEXT_PUBLIC_COLLEGE_LOGO_URL
COPY --from=deps /app/node_modules ./node_modules
COPY . .
RUN pnpm build

FROM node:26.15-alpine3.25 AS runner
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1 PORT=3000 HOSTNAME=0.0.0.0
WORKDIR /app
RUN addgroup -S app && adduser -S app -G app
COPY --from=build --chown=app:app /app/.next/standalone ./
COPY --from=build --chown=app:app /app/.next/static ./.next/static
COPY --from=build --chown=app:app /app/public ./public
USER app
EXPOSE 3000
CMD ["node", "server.js"]
