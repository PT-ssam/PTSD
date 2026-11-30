# 프론트엔드 배포 이미지: node 로 빌드(dist/)하고, root 가 아닌 nginx(8080)로 정적 파일만 서빙한다.
# 브라우저는 같은 도메인의 /api 로 요청하고, Ingress 가 /api 를 backend-api 로 보낸다 (프록시 설정 불필요).
FROM node:22-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
RUN npm run build

FROM nginxinc/nginx-unprivileged:1.27-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY security-headers.conf /etc/nginx/snippets/security-headers.conf
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 8080
