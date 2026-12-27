FROM python:3.12.16-slim-trixie AS expat-build
RUN apt-get update && apt-get install -y --no-install-recommends build-essential cmake patch pkg-config && rm -rf /var/lib/apt/lists/*
COPY docker/security /security
RUN sh /security/build-expat.sh

FROM python:3.12.16-slim-trixie
COPY --from=expat-build /out/libexpat1.deb /tmp/kls-libexpat1.deb
RUN dpkg -i /tmp/kls-libexpat1.deb && ldconfig && rm /tmp/kls-libexpat1.deb
COPY --from=expat-build /out/pyexpat*.so /usr/local/lib/python3.12/lib-dynload/
COPY --from=expat-build /out/security /usr/local/share/kls-security
RUN python /usr/local/share/kls-security/verify-expat.py
COPY shared/requirements.txt /tmp/shared-requirements.txt
RUN pip install --no-cache-dir -r /tmp/shared-requirements.txt
