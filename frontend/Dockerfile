FROM node:24-alpine AS builder
WORKDIR /app

COPY package.json package-lock.json ./
RUN npm ci

COPY . .
RUN npm run build

FROM nginx:1.27-alpine

COPY nginx.conf /etc/nginx/nginx.conf
COPY --from=builder /app/dist /usr/share/nginx/html
RUN chown -R nginx:nginx /usr/share/nginx/html

USER nginx
EXPOSE 8080

# Bỏ qua /docker-entrypoint.sh để chạy tương thích với rootfs chỉ đọc (read_only: true).
ENTRYPOINT ["nginx", "-g", "daemon off;"]
