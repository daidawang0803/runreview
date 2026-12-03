FROM alpine:3.23 AS compile
RUN apk add --no-cache nodejs npm
WORKDIR /web
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
RUN npm run build

FROM nginx:alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=compile /web/dist /usr/share/nginx/html
