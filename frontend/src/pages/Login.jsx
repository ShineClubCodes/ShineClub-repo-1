import { useState } from "react";
import { useAuth } from "@/context/AuthContext";
import { formatApiErrorDetail } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Gem, Loader2 } from "lucide-react";

export default function Login() {
  const { login } = useAuth();
  const [email, setEmail] = useState("shop.shineclub@gmail.com");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  const submit = async (e) => {
    e.preventDefault();
    setError("");
    setLoading(true);
    try {
      await login(email, password);
    } catch (err) {
      setError(formatApiErrorDetail(err.response?.data?.detail) || err.message);
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="min-h-screen flex bg-[#0d0f14] text-slate-100">
      <div className="hidden lg:flex flex-col justify-between w-[46%] p-14 bg-gradient-to-br from-white to-amber-50 border-r border-black/10">
        <div className="flex items-center gap-3">
          <div className="h-10 w-10 rounded-xl bg-amber-400 text-black grid place-items-center">
            <Gem className="h-5 w-5" />
          </div>
          <span className="text-lg font-semibold tracking-tight text-slate-900">ShineClub</span>
        </div>
        <div>
          <h1 className="text-4xl font-semibold leading-tight tracking-tight text-slate-900">
            Profitability,<br />reconciled to the rupee.
          </h1>
          <p className="mt-5 text-slate-400 max-w-md">
            Internal BI console. Orders, payments, shipments, ad spend and
            expenses — joined on the Shopify Order ID for true daily P&amp;L.
          </p>
        </div>
        <p className="text-xs text-slate-600">© 2026 ShineClub · Internal use only</p>
      </div>

      <div className="flex-1 grid place-items-center p-8">
        <form onSubmit={submit} className="w-full max-w-sm" data-testid="login-form">
          <h2 className="text-2xl font-semibold tracking-tight">Sign in</h2>
          <p className="text-sm text-slate-400 mt-1">Access the ShineClub BI console.</p>

          <div className="mt-8 space-y-4">
            <div>
              <Label htmlFor="email" className="text-slate-300">Email</Label>
              <Input
                id="email"
                data-testid="login-email-input"
                type="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                className="mt-1.5 bg-[#151821] border-white/10"
                required
              />
            </div>
            <div>
              <Label htmlFor="password" className="text-slate-300">Password</Label>
              <Input
                id="password"
                data-testid="login-password-input"
                type="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                className="mt-1.5 bg-[#151821] border-white/10"
                required
              />
            </div>

            {error && (
              <p data-testid="login-error" className="text-sm text-red-400">{error}</p>
            )}

            <Button
              type="submit"
              data-testid="login-submit-button"
              disabled={loading}
              className="w-full bg-amber-400 text-black hover:bg-amber-300"
            >
              {loading && <Loader2 className="h-4 w-4 mr-2 animate-spin" />}
              Sign in
            </Button>
          </div>
        </form>
      </div>
    </div>
  );
}
