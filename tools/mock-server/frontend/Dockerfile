FROM node:22-alpine

WORKDIR /app

COPY package.json package-lock.json ./
RUN npm ci

COPY index.html src.js mic-worklet.js vite.config.js ./

CMD ["npm", "run", "dev", "--", "--host", "0.0.0.0"]
