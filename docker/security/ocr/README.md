# Minimal OCR runtime

The application's image inputs are PNG/JPEG; scanned PDFs are rendered to an image by PDFium before OCR. Office formats use the Python extractors. Tesseract therefore does not need network downloads, archive ingestion, TIFF tools, training utilities or extra image codecs.

The build obtains leptonlib 1.84.1-4 and Tesseract 5.5.0-1 source from Debian's authenticated source indices. APT checks archive hashes against the signed Debian metadata/keyring. Source archive SHA-256 values, licensing and CMake settings are retained under /usr/local/share/kls-security in the image.

Leptonica keeps PNG/JPEG/zlib and disables TIFF/GIF/WebP/OpenJPEG. Tesseract disables archive/curl/TIFF, training tools and graphics. English trained data is copied from the Debian language package. The final stage installs only required runtime PNG/JPEG/C++ libraries and inherits the verified Python/Expat base.

This physically removes the system XML, TIFF, SASL, archive and curl dependency chain that produced additional ECR findings. It does not rename packages or suppress vulnerabilities. Pillow/PDFium retain their own maintained wheels for application extraction/rendering.

verify-ocr.py exercises actual PNG/JPEG recognition without networking. scripts/verify-security-artifact.py additionally checks native versions/linkage, forbidden system libraries, source hashes and exact application source. The final image passed 74 ingestion cases, real scanned-PDF cloud acceptance and an ECR Basic scan with zero high/critical findings.

