FROM node:24-bookworm-slim
WORKDIR /app
ENV CHROME_BIN=/usr/bin/chromium HOME=/tmp
RUN apt-get update \
    && apt-get install -y --no-install-recommends chromium fonts-liberation \
    && rm -rf /var/lib/apt/lists/* \
    && install -d -m 0700 -o 65534 -g 65534 /ipc
COPY package*.json ./
RUN npm ci --omit=dev --ignore-scripts
COPY *.mjs ./
USER 65534:65534
CMD ["node", "runner.mjs"]
