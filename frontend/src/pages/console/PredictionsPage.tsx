/* eslint-disable */
import { useState } from "react";
import { Link } from "react-router-dom";
import { Play } from "lucide-react";
import { useConsoleEnvironment } from "@/hooks/useConsoleEnvironment";
import { formatTimestamp, readField, useBackendCollection } from "@/hooks/useBackendCollection";
import {
  ApiErrorBanner,
  ConsoleDataTable,
  EndpointGapState,
  JsonViewer,
  PageHeader,
  StatusBadge,
  TableSkeleton,
} from "@/components/console/console-ui";
import type { GenericRecord } from "@/types/console";

export const PredictionsPage = () => {
  const { config, capabilities } = useConsoleEnvironment();
  const listOp = capabilities.bindings.predictions.list;
  const listQuery = useBackendCollection("predictions", listOp);
  const [selected, setSelected] = useState<GenericRecord | null>(null);

  return (
    <div className="space-y-6">
      <PageHeader
        title="Predictions"
        description="Audit recorded inference requests, deployment associations, latency, and prediction payloads."
        lastUpdated={listQuery.data?.fetchedAt}
        actions={
          <Link
            to="/console/playground"
            className="inline-flex h-[40px] items-center gap-2 border border-solid border-[#d9d9d9] bg-[#d9d9d9] px-4 font-geist text-[13px] font-medium text-[#232323] hover:opacity-90 whitespace-nowrap"
          >
            <Play className="size-3.5" aria-hidden="true" />
            <span>Open Model Playground</span>
          </Link>
        }
      />

      {!capabilities.sections.predictions.supported ? (
        <EndpointGapState
          featureName="Predictions"
          reason={capabilities.sections.predictions.reason}
          hasBaseUrl={Boolean(config.baseUrl)}
        />
      ) : (
        <>
          <ApiErrorBanner error={listQuery.error} onRetry={() => listQuery.refetch()} />

          {listQuery.isLoading ? (
            <TableSkeleton rows={5} />
          ) : (
            <ConsoleDataTable
              rows={listQuery.data?.items ?? []}
              getRowKey={(r, i) => readField(r, "id", "prediction_id", "request_id") + i}
              searchPlaceholder="Filter predictions by ID or deployment..."
              onSelectRow={setSelected}
              emptyTitle="No prediction logs available"
              emptyDescription="Invoke a prediction through the Playground or serving endpoint to inspect logs here."
              columns={[
                {
                  key: "id",
                  header: "Prediction ID",
                  mono: true,
                  render: (r) => readField(r, "prediction_id", "id"),
                },
                {
                  key: "deployment",
                  header: "Deployment ID",
                  mono: true,
                  render: (r) => readField(r, "deployment_id"),
                },
                {
                  key: "status",
                  header: "Status",
                  render: (r) => <StatusBadge value={readField(r, "status", "outcome")} />,
                },
                {
                  key: "latency",
                  header: "Latency (ms)",
                  align: "right",
                  mono: true,
                  render: (r) => readField(r, "latency_ms", "latencyMs"),
                },
                {
                  key: "created_at",
                  header: "Timestamp",
                  mono: true,
                  render: (r) => formatTimestamp(r.created_at ?? r.timestamp),
                },
              ]}
            />
          )}

          {selected && (
            <div className="border border-solid border-white/20 bg-[#1a1a1a] p-5">
              <div className="flex items-center justify-between border-b border-solid border-white/14 pb-3">
                <h2 className="font-gemunu text-[21px] font-medium text-white">
                  Prediction Record · {readField(selected, "prediction_id", "id")}
                </h2>
                <button
                  type="button"
                  onClick={() => setSelected(null)}
                  className="cursor-pointer font-geist text-[12px] text-white/60 hover:text-white"
                >
                  Close
                </button>
              </div>
              <div className="mt-4">
                <JsonViewer title="Recorded Inference Envelope" value={selected} />
              </div>
            </div>
          )}
        </>
      )}
    </div>
  );
};
