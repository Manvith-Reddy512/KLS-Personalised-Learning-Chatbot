/** Client-side mirrors of the user-service / document-service rules (the server stays authoritative). */
export const ALLOWED_EXTENSIONS = [".pdf", ".docx", ".pptx", ".txt", ".png", ".jpg", ".jpeg"] as const;
export const MAX_UPLOAD_MB = Number(import.meta.env?.VITE_MAX_UPLOAD_MB ?? 25) || 25;
export const MAX_IMAGE_UPLOAD_MB = Number(import.meta.env?.VITE_MAX_IMAGE_UPLOAD_MB ?? 10) || 10;

export function validatePassword(pw: string): string | null {
  if (pw.length < 8) return "Password must be at least 8 characters";
  if (new TextEncoder().encode(pw).length > 72) return "Password must be at most 72 bytes";
  if (!/[A-Za-z]/.test(pw) || !/\d/.test(pw)) return "Password must contain at least one letter and one digit";
  return null;
}

export function validateEmail(email: string): string | null {
  return /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email.trim()) ? null : "Enter a valid email address";
}

export function validateUpload(file: { name: string; size: number }): string | null {
  const dot = file.name.lastIndexOf(".");
  const ext = dot >= 0 ? file.name.slice(dot).toLowerCase() : "";
  if (!(ALLOWED_EXTENSIONS as readonly string[]).includes(ext)) return "Unsupported file type. Allowed: PDF, DOCX, PPTX, TXT, PNG, JPG";
  if (file.size === 0) return "The file is empty";
  const maxMb = [".png", ".jpg", ".jpeg"].includes(ext) ? MAX_IMAGE_UPLOAD_MB : MAX_UPLOAD_MB;
  if (file.size > maxMb * 1024 * 1024) return `File exceeds the ${maxMb} MB limit`;
  return null;
}

export function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}
