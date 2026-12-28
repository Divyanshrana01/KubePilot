import { useState, type FormEvent } from "react";
import { ApiError } from "@/api/client";
import { useAuth } from "@/auth/AuthContext";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Spinner } from "@/components/ui/spinner";
import { Welcome } from "./Welcome";

export function Login() {
  const { login, register } = useAuth();
  const [mode, setMode] = useState<"login" | "register">("login");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const action = mode === "login" ? "Sign in" : "Create account";

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setBusy(true);
    try {
      if (mode === "login") await login(username, password);
      else await register(username, password);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Can't reach the server. Check that the API is running.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Welcome>
      <form onSubmit={onSubmit} className="ask-box p-4">
        <div className="grid items-end gap-3 sm:grid-cols-[1fr_1fr_auto]">
          <label className="space-y-1.5 text-sm font-semibold">
            <span>Username</span>
            <Input
              id="username"
              value={username}
              autoComplete="username"
              onChange={(e) => setUsername(e.target.value)}
              required
            />
          </label>
          <label className="space-y-1.5 text-sm font-semibold">
            <span>Password</span>
            <Input
              id="password"
              type="password"
              value={password}
              autoComplete={mode === "login" ? "current-password" : "new-password"}
              onChange={(e) => setPassword(e.target.value)}
              required
            />
          </label>
          <Button type="submit" disabled={busy}>
            {busy && <Spinner />}
            {action}
          </Button>
        </div>
        {error && (
          <p role="alert" className="mt-3 font-medium text-destructive">
            {error}
          </p>
        )}
      </form>
      <button
        type="button"
        className="mt-5 rounded font-medium underline decoration-border decoration-2 underline-offset-4 hover:decoration-marker"
        onClick={() => {
          setMode((m) => (m === "login" ? "register" : "login"));
          setError(null);
        }}
      >
        {mode === "login" ? "No account? Create one" : "Already have an account? Sign in"}
      </button>
    </Welcome>
  );
}
