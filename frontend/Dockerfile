FROM node:22-alpine AS build

WORKDIR /app

COPY package*.json ./
RUN npm ci

COPY . .
# Vite embeds VITE_* values at build time; these are public SPA settings, never secrets.
ARG VITE_AUTH_PROVIDER=local
ARG VITE_MAX_UPLOAD_MB=25
ARG VITE_MAX_IMAGE_UPLOAD_MB=10
ARG VITE_COGNITO_DOMAIN=
ARG VITE_COGNITO_CLIENT_ID=
ARG VITE_COGNITO_REDIRECT_URI=
ARG VITE_COGNITO_LOGOUT_URI=
ARG VITE_COGNITO_SCOPES="openid email profile"
ENV VITE_AUTH_PROVIDER=${VITE_AUTH_PROVIDER}
ENV VITE_MAX_UPLOAD_MB=${VITE_MAX_UPLOAD_MB}
ENV VITE_MAX_IMAGE_UPLOAD_MB=${VITE_MAX_IMAGE_UPLOAD_MB}
ENV VITE_COGNITO_DOMAIN=${VITE_COGNITO_DOMAIN}
ENV VITE_COGNITO_CLIENT_ID=${VITE_COGNITO_CLIENT_ID}
ENV VITE_COGNITO_REDIRECT_URI=${VITE_COGNITO_REDIRECT_URI}
ENV VITE_COGNITO_LOGOUT_URI=${VITE_COGNITO_LOGOUT_URI}
ENV VITE_COGNITO_SCOPES=${VITE_COGNITO_SCOPES}
RUN npm run build

FROM debian:trixie-slim
# Install only the static/API gateway. Debian supplies maintained NGINX security
# patches without optional image-filter, XML/font or Java/template dependencies.
RUN apt-get update && apt-get upgrade -y \
    && apt-get install -y --no-install-recommends nginx ca-certificates \
    && rm -f /etc/nginx/sites-enabled/default \
    && rm -rf /var/lib/apt/lists/*

COPY --from=build /app/dist /usr/share/nginx/html
COPY nginx.conf /etc/nginx/conf.d/default.conf

EXPOSE 80

CMD ["nginx", "-g", "daemon off;"]
