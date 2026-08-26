FROM node:22-alpine AS build
WORKDIR /app
COPY package*.json ./
RUN npm ci
COPY . .
RUN npm run build
FROM nginx:1.27-alpine
COPY --from=build /app/dist /usr/share/nginx/html
COPY nginx.conf /etc/nginx/conf.d/default.conf
# 127.0.0.1 rather than localhost: nginx listens on IPv4 only and busybox wget
# resolves localhost to ::1 first.
HEALTHCHECK CMD wget -q -O /dev/null http://127.0.0.1/ || exit 1
