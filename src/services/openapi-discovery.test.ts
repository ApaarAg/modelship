import assert from "node:assert/strict";
import test from "node:test";
import { discoverCapabilities, fillOperationPath, parseOpenApiDocument } from "./openapi-discovery";
import type { OpenApiDocument } from "../types/console";

test("discoverCapabilities marks API-backed sections unsupported when no OpenAPI document is loaded", () => {
  const caps = discoverCapabilities(null);
  assert.equal(caps.specLoaded, false);
  assert.equal(caps.operations.length, 0);
  assert.equal(caps.sections.overview.supported, true);
  assert.equal(caps.sections.settings.supported, true);
  assert.equal(caps.sections.experiments.supported, false);
  assert.equal(caps.sections.releases.supported, false);
  assert.equal(caps.sections.rollbacks.supported, false);
  assert.equal(caps.sections.playground.supported, false);
  assert.equal(caps.environments, undefined);
});

test("parseOpenApiDocument resolves $ref schemas and discovers Phase 1 endpoints accurately", () => {
  const doc: OpenApiDocument = {
    openapi: "3.1.0",
    info: { title: "ModelShip Control Plane", version: "1.0.0" },
    components: {
      schemas: {
        ReleaseCreate: {
          type: "object",
          properties: {
            candidate_id: { type: "string" },
            version: { type: "string" },
          },
        },
      },
    },
    paths: {
      "/api/v1/health": {
        get: { summary: "Health Check", responses: { "200": { description: "OK" } } },
      },
      "/api/v1/environments": {
        get: { summary: "List Environments", responses: { "200": { description: "OK" } } },
      },
      "/api/v1/auth/login": {
        post: { summary: "Login", responses: { "200": { description: "Tokens" } } },
      },
      "/api/v1/auth/refresh": {
        post: { summary: "Refresh", responses: { "200": { description: "Refreshed" } } },
      },
      "/api/v1/releases": {
        get: { summary: "List Releases", responses: { "200": { description: "OK" } } },
        post: {
          summary: "Create Release",
          security: [{ BearerAuth: [] }],
          requestBody: {
            required: true,
            content: {
              "application/json": {
                schema: { $ref: "#/components/schemas/ReleaseCreate" },
              },
            },
          },
          responses: { "201": { description: "Created" } },
        },
      },
      "/api/v1/releases/{release_id}/sign": {
        post: { summary: "Sign Release", responses: { "200": { description: "Signed" } } },
      },
      "/api/v1/deployments": {
        get: { summary: "List Deployments", responses: { "200": { description: "OK" } } },
      },
      "/api/v1/deployments/{deployment_id}/predict": {
        post: { summary: "Run Inference", responses: { "200": { description: "Prediction" } } },
      },
    },
  };

  const ops = parseOpenApiDocument(doc);
  assert.equal(ops.length, 9);
  const createRelease = ops.find((o) => o.id === "POST:/api/v1/releases");
  assert.ok(createRelease);
  assert.equal(createRelease.requiresAuth, true);
  assert.ok(createRelease.requestBodySchema?.properties);

  const caps = discoverCapabilities(doc);
  assert.equal(caps.specLoaded, true);
  assert.equal(caps.health?.path, "/api/v1/health");
  assert.equal(caps.environments?.path, "/api/v1/environments");
  assert.equal(caps.auth.login?.path, "/api/v1/auth/login");
  assert.equal(caps.auth.refresh?.path, "/api/v1/auth/refresh");
  assert.equal(caps.sections.releases.supported, true);
  assert.equal(caps.sections.rollbacks.supported, false);
  assert.equal(caps.sections.playground.supported, true);
  assert.equal(caps.bindings.releases.actions.sign?.path, "/api/v1/releases/{release_id}/sign");
});

test("fillOperationPath substitutes named and fallback route parameters cleanly", () => {
  assert.equal(
    fillOperationPath("/api/v1/releases/{release_id}/promote", { release_id: "rel-42" }),
    "/api/v1/releases/rel-42/promote",
  );
  assert.equal(
    fillOperationPath("/api/v1/models/{model_id}", { id: "fraud/v2" }),
    "/api/v1/models/fraud%2Fv2",
  );
});

test("discoverCapabilities binds nested ML workflow endpoints (runs, compare, evaluate jobs, artifact download)", () => {
  const doc: OpenApiDocument = {
    openapi: "3.1.0",
    info: { title: "ModelShip M10 API", version: "2.0.0" },
    paths: {
      "/api/v1/experiments": { get: { responses: { "200": { description: "OK" } } }, post: { responses: { "201": { description: "Created" } } } },
      "/api/v1/experiments/{experiment_id}": { get: { responses: { "200": { description: "OK" } } } },
      "/api/v1/experiments/{experiment_id}/runs": { get: { responses: { "200": { description: "OK" } } } },
      "/api/v1/experiments/{experiment_id}/runs/{run_id}": { get: { responses: { "200": { description: "OK" } } } },
      "/api/v1/runs/compare": { post: { responses: { "200": { description: "Compare" } } } },
      "/api/v1/artifacts/{artifact_id}/download": { get: { responses: { "200": { description: "File" } } } },
      "/api/v1/candidates": { get: { responses: { "200": { description: "OK" } } } },
      "/api/v1/candidates/{candidate_id}": { get: { responses: { "200": { description: "OK" } } } },
      "/api/v1/candidates/{candidate_id}/evaluate": { post: { responses: { "202": { description: "Queued" } } } },
      "/api/v1/jobs/{job_id}": { get: { responses: { "200": { description: "Status" } } } },
    },
  };

  const caps = discoverCapabilities(doc);
  assert.equal(caps.bindings.experiments.detail?.path, "/api/v1/experiments/{experiment_id}");
  assert.equal(caps.bindings.experiments.actions.create?.path, "/api/v1/experiments");
  assert.equal(caps.bindings.experiments.actions.runs?.path, "/api/v1/experiments/{experiment_id}/runs");
  assert.equal(caps.bindings.runs.detail?.path, "/api/v1/experiments/{experiment_id}/runs/{run_id}");
  assert.equal(caps.bindings.runs.actions.compare?.path, "/api/v1/runs/compare");
  assert.equal(caps.bindings.artifacts.actions.download?.path, "/api/v1/artifacts/{artifact_id}/download");
  assert.equal(caps.bindings.candidates.actions.evaluate?.path, "/api/v1/candidates/{candidate_id}/evaluate");
  assert.equal(caps.bindings.candidates.actions.jobStatus?.path, "/api/v1/jobs/{job_id}");
});

