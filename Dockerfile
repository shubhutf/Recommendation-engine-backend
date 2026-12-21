FROM node:22-slim
ENV NODE_ENV=production
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --omit=dev
COPY server.js recommendationRoutes.js recommendationService.js aiExplanationService.js ./
COPY config ./config
COPY analytics ./analytics
COPY src ./src
COPY scripts ./scripts
COPY ml-service/artifacts ./ml-service/artifacts
COPY ml-service/data/catalog.json ./ml-service/data/catalog.json
USER node
CMD ["node", "server.js"]
