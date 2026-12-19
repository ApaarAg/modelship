import { lazy, Suspense } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { GlassProvider } from "@/components/glassyui/glass-provider";
import Hero32 from "@/components/originkit/hero-32";
import { ConsoleErrorBoundary } from "@/components/console/ConsoleErrorBoundary";
import { ProtectedConsoleRoute } from "@/components/console/ProtectedConsoleRoute";
import { ConsoleEnvironmentProvider } from "@/hooks/useConsoleEnvironment";

const ConsoleLayout = lazy(() =>
  import("@/layouts/ConsoleLayout").then((m) => ({ default: m.ConsoleLayout })),
);
const AccessPage = lazy(() =>
  import("@/pages/console/AccessPage").then((m) => ({ default: m.AccessPage })),
);
const AlertsPage = lazy(() =>
  import("@/pages/console/AlertsPage").then((m) => ({ default: m.AlertsPage })),
);
const ApiDocsPage = lazy(() =>
  import("@/pages/console/ApiDocsAndPlaygroundPage").then((m) => ({ default: m.ApiDocsPage })),
);
const CandidateDetailPage = lazy(() =>
  import("@/pages/console/CandidateDetailPage").then((m) => ({ default: m.CandidateDetailPage })),
);
const CandidatesPage = lazy(() =>
  import("@/pages/console/CandidatesPage").then((m) => ({ default: m.CandidatesPage })),
);
const ConsoleLoginPage = lazy(() =>
  import("@/pages/console/ConsoleLoginPage").then((m) => ({ default: m.ConsoleLoginPage })),
);
const DeploymentsPage = lazy(() =>
  import("@/pages/console/DeploymentsPage").then((m) => ({ default: m.DeploymentsPage })),
);
const ExperimentDetailPage = lazy(() =>
  import("@/pages/console/ExperimentDetailPage").then((m) => ({ default: m.ExperimentDetailPage })),
);
const ExperimentRunDetailPage = lazy(() =>
  import("@/pages/console/ExperimentRunDetailPage").then((m) => ({
    default: m.ExperimentRunDetailPage,
  })),
);
const ExperimentsPage = lazy(() =>
  import("@/pages/console/ExperimentsPage").then((m) => ({ default: m.ExperimentsPage })),
);
const ExportsPage = lazy(() =>
  import("@/pages/console/ExportsPage").then((m) => ({ default: m.ExportsPage })),
);
const JobsPage = lazy(() =>
  import("@/pages/console/JobsPage").then((m) => ({ default: m.JobsPage })),
);
const ModelDetailPage = lazy(() =>
  import("@/pages/console/ModelDetailPage").then((m) => ({ default: m.ModelDetailPage })),
);
const ModelsPage = lazy(() =>
  import("@/pages/console/ModelsPage").then((m) => ({ default: m.ModelsPage })),
);
const MonitoringPage = lazy(() =>
  import("@/pages/console/MonitoringPage").then((m) => ({ default: m.MonitoringPage })),
);
const OverviewPage = lazy(() =>
  import("@/pages/console/OverviewPage").then((m) => ({ default: m.OverviewPage })),
);
const PlaygroundPage = lazy(() =>
  import("@/pages/console/PlaygroundPage").then((m) => ({ default: m.PlaygroundPage })),
);
const PredictionsPage = lazy(() =>
  import("@/pages/console/PredictionsPage").then((m) => ({ default: m.PredictionsPage })),
);
const ReleasesPage = lazy(() =>
  import("@/pages/console/ReleasesPage").then((m) => ({ default: m.ReleasesPage })),
);
const RollbacksPage = lazy(() =>
  import("@/pages/console/RollbacksPage").then((m) => ({ default: m.RollbacksPage })),
);
const SettingsPage = lazy(() =>
  import("@/pages/console/SettingsPage").then((m) => ({ default: m.SettingsPage })),
);

const RouteFallback = () => (
  <div className="flex min-h-[280px] items-center justify-center bg-[#141414] p-6">
    <div className="flex items-center gap-3 font-geist-mono text-[12px] text-white/55">
      <span className="inline-block size-2 animate-pulse bg-cyan-400" aria-hidden="true" />
      <span>Loading view...</span>
    </div>
  </div>
);

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      refetchOnWindowFocus: false,
      retry: false,
    },
  },
});

export default function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <GlassProvider defaultTheme="dark">
          <ConsoleEnvironmentProvider>
            <ConsoleErrorBoundary>
              <Suspense fallback={<RouteFallback />}>
                <Routes>
                  <Route path="/" element={<Hero32 />} />
                  <Route path="/console" element={<ConsoleLayout />}>
                    <Route path="login" element={<ConsoleLoginPage />} />
                    <Route
                      index
                      element={
                        <ProtectedConsoleRoute>
                          <OverviewPage />
                        </ProtectedConsoleRoute>
                      }
                    />
                    <Route
                      path="experiments"
                      element={
                        <ProtectedConsoleRoute>
                          <ExperimentsPage />
                        </ProtectedConsoleRoute>
                      }
                    />
                    <Route
                      path="experiments/:experimentId"
                      element={
                        <ProtectedConsoleRoute>
                          <ExperimentDetailPage />
                        </ProtectedConsoleRoute>
                      }
                    />
                    <Route
                      path="experiments/:experimentId/runs/:runId"
                      element={
                        <ProtectedConsoleRoute>
                          <ExperimentRunDetailPage />
                        </ProtectedConsoleRoute>
                      }
                    />
                    <Route
                      path="models"
                      element={
                        <ProtectedConsoleRoute>
                          <ModelsPage />
                        </ProtectedConsoleRoute>
                      }
                    />
                    <Route
                      path="models/:modelId"
                      element={
                        <ProtectedConsoleRoute>
                          <ModelDetailPage />
                        </ProtectedConsoleRoute>
                      }
                    />
                    <Route
                      path="candidates"
                      element={
                        <ProtectedConsoleRoute>
                          <CandidatesPage />
                        </ProtectedConsoleRoute>
                      }
                    />
                    <Route
                      path="candidates/:candidateId"
                      element={
                        <ProtectedConsoleRoute>
                          <CandidateDetailPage />
                        </ProtectedConsoleRoute>
                      }
                    />
                    <Route
                      path="releases"
                      element={
                        <ProtectedConsoleRoute>
                          <ReleasesPage />
                        </ProtectedConsoleRoute>
                      }
                    />
                    <Route
                      path="exports"
                      element={
                        <ProtectedConsoleRoute>
                          <ExportsPage />
                        </ProtectedConsoleRoute>
                      }
                    />
                    <Route
                      path="deployments"
                      element={
                        <ProtectedConsoleRoute>
                          <DeploymentsPage />
                        </ProtectedConsoleRoute>
                      }
                    />
                    <Route
                      path="rollbacks"
                      element={
                        <ProtectedConsoleRoute>
                          <RollbacksPage />
                        </ProtectedConsoleRoute>
                      }
                    />
                    <Route
                      path="predictions"
                      element={
                        <ProtectedConsoleRoute>
                          <PredictionsPage />
                        </ProtectedConsoleRoute>
                      }
                    />
                    <Route
                      path="monitoring"
                      element={
                        <ProtectedConsoleRoute>
                          <MonitoringPage />
                        </ProtectedConsoleRoute>
                      }
                    />
                    <Route
                      path="alerts"
                      element={
                        <ProtectedConsoleRoute>
                          <AlertsPage />
                        </ProtectedConsoleRoute>
                      }
                    />
                    <Route
                      path="jobs"
                      element={
                        <ProtectedConsoleRoute>
                          <JobsPage />
                        </ProtectedConsoleRoute>
                      }
                    />
                    <Route
                      path="playground"
                      element={
                        <ProtectedConsoleRoute>
                          <PlaygroundPage />
                        </ProtectedConsoleRoute>
                      }
                    />
                    <Route
                      path="api-reference"
                      element={
                        <ProtectedConsoleRoute>
                          <ApiDocsPage />
                        </ProtectedConsoleRoute>
                      }
                    />
                    <Route
                      path="api-docs"
                      element={<Navigate to="/console/api-reference" replace />}
                    />
                    <Route
                      path="access"
                      element={
                        <ProtectedConsoleRoute requireAdmin>
                          <AccessPage />
                        </ProtectedConsoleRoute>
                      }
                    />
                    <Route path="settings" element={<SettingsPage />} />
                    <Route path="*" element={<Navigate to="/console" replace />} />
                  </Route>
                  <Route path="*" element={<Navigate to="/" replace />} />
                </Routes>
              </Suspense>
            </ConsoleErrorBoundary>
          </ConsoleEnvironmentProvider>
        </GlassProvider>
      </BrowserRouter>
    </QueryClientProvider>
  );
}
