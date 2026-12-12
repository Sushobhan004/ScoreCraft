export class ApiRequestError extends Error {
  code: string;
  status: number;
  requestId?: string;

  constructor(code: string, message: string, status: number, requestId?: string) {
    super(message);
    this.code = code;
    this.status = status;
    this.requestId = requestId;
  }
}

function getCookie(name: string): string {
  const match = document.cookie.match(new RegExp(`(^| )${name}=([^;]+)`));
  return match ? decodeURIComponent(match[2]) : "";
}

export async function ensureCsrfCookie(): Promise<void> {
  if (!getCookie("mcq_csrf")) {
    await fetch("/api/v1/auth/csrf", { credentials: "include" });
  }
}

export async function apiRequest<T>(path: string, options: RequestInit = {}): Promise<T> {
  const method = (options.method || "GET").toUpperCase();
  const headers = new Headers(options.headers || {});

  if (!["GET", "HEAD", "OPTIONS"].includes(method)) {
    await ensureCsrfCookie();
    const csrf = getCookie("mcq_csrf");
    if (csrf) {
      headers.set("X-CSRFToken", csrf);
    }
  }

  if (options.body && !(options.body instanceof FormData) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }

  const res = await fetch(`/api/v1${path}`, {
    ...options,
    method,
    headers,
    credentials: "include",
  });

  const payload = await res.json().catch(() => null);
  if (!res.ok) {
    const err = payload?.error;
    throw new ApiRequestError(
      err?.code || "REQUEST_FAILED",
      err?.message || `Request failed (${res.status})`,
      res.status,
      err?.request_id
    );
  }
  return (payload?.data ?? payload) as T;
}

export async function apiUploadWithProgress<T>(
  path: string,
  formData: FormData,
  onProgress?: (percent: number) => void
): Promise<T> {
  await ensureCsrfCookie();
  const csrf = getCookie("mcq_csrf");

  return new Promise<T>((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `/api/v1${path}`, true);
    xhr.withCredentials = true;
    if (csrf) {
      xhr.setRequestHeader("X-CSRFToken", csrf);
    }

    xhr.upload.onprogress = (ev) => {
      if (onProgress && ev.lengthComputable && ev.total > 0) {
        onProgress(Math.min(99, Math.round((ev.loaded / ev.total) * 100)));
      }
    };

    xhr.onload = () => {
      if (onProgress) onProgress(100);
      let payload: { data?: T; error?: { code?: string; message?: string; request_id?: string } } | null = null;
      try {
        payload = xhr.responseText ? JSON.parse(xhr.responseText) : null;
      } catch {
        payload = null;
      }
      if (xhr.status < 200 || xhr.status >= 300) {
        const err = payload?.error;
        reject(
          new ApiRequestError(
            err?.code || "REQUEST_FAILED",
            err?.message || `Upload failed (${xhr.status})`,
            xhr.status,
            err?.request_id
          )
        );
        return;
      }
      resolve((payload?.data ?? payload) as T);
    };

    xhr.onerror = () => {
      reject(new ApiRequestError("NETWORK_ERROR", "Network error while uploading file.", 0));
    };

    xhr.send(formData);
  });
}

export function base64UrlToUint8Array(base64url: string): Uint8Array<ArrayBuffer> {
  const padding = "=".repeat((4 - (base64url.length % 4)) % 4);
  const base64 = (base64url + padding).replace(/-/g, "+").replace(/_/g, "/");
  const raw = window.atob(base64);
  const buffer = new ArrayBuffer(raw.length);
  const arr = new Uint8Array(buffer);
  for (let i = 0; i < raw.length; i++) arr[i] = raw.charCodeAt(i);
  return arr;
}

export function arrayBufferToBase64Url(buf: ArrayBuffer): string {
  const bytes = new Uint8Array(buf);
  let str = "";
  for (let i = 0; i < bytes.byteLength; i++) str += String.fromCharCode(bytes[i]);
  return window.btoa(str).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

export async function performWebAuthnRegistration(optionsJson: Record<string, unknown>) {
  const publicKey: PublicKeyCredentialCreationOptions = {
    ...(optionsJson as unknown as PublicKeyCredentialCreationOptions),
    challenge: base64UrlToUint8Array(optionsJson.challenge as string),
    user: {
      ...(optionsJson.user as PublicKeyCredentialUserEntity & { id: string }),
      id: base64UrlToUint8Array((optionsJson.user as { id: string }).id),
    },
    excludeCredentials: ((optionsJson.excludeCredentials as Array<{ id: string; type: PublicKeyCredentialType }>) || []).map(
      (c) => ({ ...c, id: base64UrlToUint8Array(c.id) })
    ),
  };

  const cred = (await navigator.credentials.create({ publicKey })) as PublicKeyCredential;
  const resp = cred.response as AuthenticatorAttestationResponse;
  return {
    id: cred.id,
    rawId: arrayBufferToBase64Url(cred.rawId),
    type: cred.type,
    response: {
      attestationObject: arrayBufferToBase64Url(resp.attestationObject),
      clientDataJSON: arrayBufferToBase64Url(resp.clientDataJSON),
      transports: resp.getTransports ? resp.getTransports() : [],
    },
  };
}

export async function performWebAuthnAuthentication(optionsJson: Record<string, unknown>) {
  const publicKey: PublicKeyCredentialRequestOptions = {
    ...(optionsJson as unknown as PublicKeyCredentialRequestOptions),
    challenge: base64UrlToUint8Array(optionsJson.challenge as string),
    allowCredentials: ((optionsJson.allowCredentials as Array<{ id: string; type: PublicKeyCredentialType }>) || []).map(
      (c) => ({ ...c, id: base64UrlToUint8Array(c.id) })
    ),
  };

  const cred = (await navigator.credentials.get({ publicKey })) as PublicKeyCredential;
  const resp = cred.response as AuthenticatorAssertionResponse;
  return {
    id: cred.id,
    rawId: arrayBufferToBase64Url(cred.rawId),
    type: cred.type,
    response: {
      authenticatorData: arrayBufferToBase64Url(resp.authenticatorData),
      clientDataJSON: arrayBufferToBase64Url(resp.clientDataJSON),
      signature: arrayBufferToBase64Url(resp.signature),
      userHandle: resp.userHandle ? arrayBufferToBase64Url(resp.userHandle) : null,
    },
  };
}
