import { API_BASE, extractErrorDetail } from "./chat";

export interface UserPublic {
  id: string;
  email: string;
}

export interface AuthResponse {
  access_token: string;
  user: UserPublic;
}

export interface AuthConfig {
  signup_enabled: boolean;
  email_verification_required: boolean;
  password_reset_enabled: boolean;
}

const TOKEN_KEY = "sa_access_token";
const USER_KEY = "sa_user";

export function getToken(): string | null {
  return localStorage.getItem(TOKEN_KEY);
}

export function getStoredUser(): UserPublic | null {
  const raw = localStorage.getItem(USER_KEY);
  if (!raw) return null;
  try {
    return JSON.parse(raw) as UserPublic;
  } catch {
    return null;
  }
}

function persistAuth(auth: AuthResponse): void {
  localStorage.setItem(TOKEN_KEY, auth.access_token);
  localStorage.setItem(USER_KEY, JSON.stringify(auth.user));
}

export function clearAuth(): void {
  localStorage.removeItem(TOKEN_KEY);
  localStorage.removeItem(USER_KEY);
}

async function postJson<T>(path: string, body: unknown): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`${API_BASE}${path}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
  } catch {
    throw new Error("Can't reach the server. Check your connection and try again.");
  }
  const text = await res.text();
  if (!res.ok) throw new Error(extractErrorDetail(text, res.status));
  return JSON.parse(text) as T;
}

async function authenticate(path: string, body: unknown): Promise<AuthResponse> {
  const auth = await postJson<AuthResponse>(path, body);
  persistAuth(auth);
  return auth;
}

const DEFAULT_CONFIG: AuthConfig = {
  signup_enabled: true,
  email_verification_required: false,
  password_reset_enabled: false,
};

export async function fetchAuthConfig(): Promise<AuthConfig> {
  try {
    const res = await fetch(`${API_BASE}/auth/config`);
    if (!res.ok) return DEFAULT_CONFIG;
    return { ...DEFAULT_CONFIG, ...(await res.json()) };
  } catch {
    return DEFAULT_CONFIG;
  }
}

export function signup(email: string, password: string): Promise<AuthResponse> {
  return authenticate("/auth/signup", { email, password });
}

export function login(email: string, password: string): Promise<AuthResponse> {
  return authenticate("/auth/login", { email, password });
}

/** Step 1 of email-verified sign-up: email a 6-digit code. */
export function requestSignupCode(email: string): Promise<{ resend_after: number }> {
  return postJson("/auth/signup/request-code", { email });
}

/** Steps 2+3: check the code, then create the account. */
export async function completeVerifiedSignup(
  email: string,
  code: string,
  password: string,
): Promise<AuthResponse> {
  const { signup_token } = await postJson<{ signup_token: string }>("/auth/signup/verify-code", {
    email,
    code,
  });
  return authenticate("/auth/signup/complete", { signup_token, password });
}

export function requestPasswordReset(email: string): Promise<{ resend_after: number }> {
  return postJson("/auth/password/forgot", { email });
}

export function resetPassword(
  email: string,
  code: string,
  newPassword: string,
): Promise<AuthResponse> {
  return authenticate("/auth/password/reset", { email, code, new_password: newPassword });
}

export async function fetchMe(): Promise<UserPublic> {
  const token = getToken();
  if (!token) throw new Error("Not authenticated");

  const res = await fetch(`${API_BASE}/auth/me`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  if (!res.ok) {
    clearAuth();
    throw new Error("Session expired");
  }
  return res.json();
}

export function logout(): void {
  clearAuth();
}
