import { useCallback, useEffect, useState } from "react";
import {
  getToken,
  getStoredUser,
  login as apiLogin,
  signup as apiSignup,
  completeVerifiedSignup as apiCompleteVerifiedSignup,
  resetPassword as apiResetPassword,
  logout as apiLogout,
  fetchMe,
  type AuthResponse,
  type UserPublic,
} from "../api/auth";

export function useAuth() {
  const [user, setUser] = useState<UserPublic | null>(() => getStoredUser());
  // Only true while an existing token is being re-validated on load.
  const [isCheckingSession, setIsCheckingSession] = useState<boolean>(() => !!getToken());

  useEffect(() => {
    if (!getToken()) return;
    fetchMe()
      .then((me) => setUser(me))
      .catch(() => setUser(null))
      .finally(() => setIsCheckingSession(false));
  }, []);

  const adopt = useCallback((auth: AuthResponse) => {
    setUser(auth.user);
    return auth;
  }, []);

  const login = useCallback(
    async (email: string, password: string) => adopt(await apiLogin(email, password)),
    [adopt],
  );

  const signup = useCallback(
    async (email: string, password: string) => adopt(await apiSignup(email, password)),
    [adopt],
  );

  const completeVerifiedSignup = useCallback(
    async (email: string, code: string, password: string) =>
      adopt(await apiCompleteVerifiedSignup(email, code, password)),
    [adopt],
  );

  const resetPassword = useCallback(
    async (email: string, code: string, newPassword: string) =>
      adopt(await apiResetPassword(email, code, newPassword)),
    [adopt],
  );

  const logout = useCallback(() => {
    apiLogout();
    setUser(null);
  }, []);

  return {
    user,
    isAuthenticated: !!user,
    isCheckingSession,
    login,
    signup,
    completeVerifiedSignup,
    resetPassword,
    logout,
  };
}
