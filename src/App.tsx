import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { GlassProvider } from "@/components/glassyui/glass-provider";
import Hero32 from "@/components/originkit/hero-32";
import { ProtectedConsoleRoute } from "@/components/console/ProtectedConsoleRoute";
import { ConsoleEnvironmentProvider } from "@/hooks/useConsoleEnvironment";
import { ConsoleLayout } from "@/layouts/ConsoleLayout";
import { CandidateDetailPage } from "@/pages/console/CandidateDetailPage";
import { CandidatesPage } from "@/pages/console/CandidatesPage";
import { ConsoleLoginPage } from "@/pages/console/ConsoleLoginPage";
import { ExperimentDetailPage } from "@/pages/console/ExperimentDetailPage";
import { ExperimentRunDetailPage } from "@/pages/console/ExperimentRunDetailPage";
import { ExperimentsPage } from "@/pages/console/ExperimentsPage";
import { ModelDetailPage } from "@/pages/console/ModelDetailPage";
import { ModelsPage } from "@/pages/console/ModelsPage";
import { OverviewPage } from "@/pages/console/OverviewPage";
import { Phase2PlaceholderPage } from "@/pages/console/Phase2PlaceholderPage";
import { SettingsPage } from "@/pages/console/SettingsPage";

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
                      <Phase2PlaceholderPage sectionKey="releases" />
                    </ProtectedConsoleRoute>
                  }
                />
                <Route
                  path="deployments"
                  element={
                    <ProtectedConsoleRoute>
                      <Phase2PlaceholderPage sectionKey="deployments" />
                    </ProtectedConsoleRoute>
                  }
                />
                <Route
                  path="rollbacks"
                  element={
                    <ProtectedConsoleRoute>
                      <Phase2PlaceholderPage sectionKey="rollbacks" />
                    </ProtectedConsoleRoute>
                  }
                />
                <Route
                  path="predictions"
                  element={
                    <ProtectedConsoleRoute>
                      <Phase2PlaceholderPage sectionKey="predictions" />
                    </ProtectedConsoleRoute>
                  }
                />
                <Route
                  path="monitoring"
                  element={
                    <ProtectedConsoleRoute>
                      <Phase2PlaceholderPage sectionKey="monitoring" />
                    </ProtectedConsoleRoute>
                  }
                />
                <Route
                  path="alerts"
                  element={
                    <ProtectedConsoleRoute>
                      <Phase2PlaceholderPage sectionKey="alerts" />
                    </ProtectedConsoleRoute>
                  }
                />
                <Route
                  path="playground"
                  element={
                    <ProtectedConsoleRoute>
                      <Phase2PlaceholderPage sectionKey="playground" />
                    </ProtectedConsoleRoute>
                  }
                />
                <Route
                  path="api-reference"
                  element={
                    <ProtectedConsoleRoute>
                      <Phase2PlaceholderPage sectionKey="api-docs" />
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
                      <Phase2PlaceholderPage sectionKey="access" />
                    </ProtectedConsoleRoute>
                  }
                />
                <Route path="settings" element={<SettingsPage />} />
                <Route path="*" element={<Navigate to="/console" replace />} />
              </Route>
              <Route path="*" element={<Navigate to="/" replace />} />
            </Routes>
          </ConsoleEnvironmentProvider>
        </GlassProvider>
      </BrowserRouter>
    </QueryClientProvider>
  );
}
