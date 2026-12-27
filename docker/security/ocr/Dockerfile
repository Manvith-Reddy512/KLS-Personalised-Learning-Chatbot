FROM kls3/python-secure:3.12.16-expat2.11.0-kls1 AS build
COPY build-ocr.sh /tmp/build-ocr.sh
RUN sh /tmp/build-ocr.sh

FROM kls3/python-secure:3.12.16-expat2.11.0-kls1
RUN apt-get update && apt-get upgrade -y \
    && apt-get install -y --no-install-recommends libjpeg62-turbo libpng16-16t64 libstdc++6 zlib1g \
    && rm -rf /var/lib/apt/lists/*
COPY --from=build /opt/ocr/ /usr/local/
ENV TESSDATA_PREFIX=/usr/local/share/tessdata
RUN ldconfig && tesseract --version && tesseract --list-langs \
    && test ! -e /usr/lib/x86_64-linux-gnu/libxml2.so.2 \
    && test ! -e /usr/lib/x86_64-linux-gnu/libtiff.so.6 \
    && test ! -e /usr/lib/x86_64-linux-gnu/libsasl2.so.2
