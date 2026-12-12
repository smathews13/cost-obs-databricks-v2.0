import { useEffect, useState, type ReactNode } from "react";

interface DeploymentPath {
  path: string;
  supported: boolean;
  message: string;
}

/**
 * Shows a full-page notice instead of the app when the backend reports an
 * unsupported install (created with Deploy from Git instead of the bundle).
 * Any failure to read the status renders the app normally.
 */
export function DeploymentGate({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<DeploymentPath | null>(null);

  useEffect(() => {
    let cancelled = false;
    fetch("/api/deployment-path")
      .then((res) => (res.ok ? res.json() : null))
      .then((body: DeploymentPath | null) => {
        if (!cancelled && body) setStatus(body);
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, []);

  if (status && status.supported === false) {
    return (
      <main className="min-h-screen flex items-center justify-center bg-gray-50 p-6">
        <section
          role="alert"
          className="max-w-xl w-full bg-white border border-red-200 rounded-lg p-6"
        >
          <h1 className="text-lg font-semibold text-[#1B3139]">
            Unsupported installation
          </h1>
          <p className="mt-3 text-sm text-gray-700">{status.message}</p>
          <pre className="mt-4 text-xs bg-gray-100 text-gray-700 rounded p-3 overflow-x-auto">
            {"cd bundle\ndatabricks bundle deploy -t fresh \\\n  --var=\"catalog=<catalog>\" \\\n  --var=\"schema=cost_obs\" \\\n  --var=\"warehouse_id=<warehouse_id>\"\ndatabricks bundle run cost_obs_setup -t fresh"}
          </pre>
        </section>
      </main>
    );
  }
  return <>{children}</>;
}
