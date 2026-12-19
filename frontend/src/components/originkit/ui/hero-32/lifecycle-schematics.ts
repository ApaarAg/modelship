import type { LifecycleStage } from "@/components/originkit/ui/hero-32/lifecycle-data";

const svgUri = (body: string) =>
  `data:image/svg+xml;utf8,${encodeURIComponent(
    `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 600 470" width="600" height="470" fill="none">
      <defs>
        <pattern id="g" width="20" height="20" patternUnits="userSpaceOnUse">
          <circle cx="1" cy="1" r="0.8" fill="rgba(255,255,255,0.08)" />
        </pattern>
        <radialGradient id="glow" cx="72%" cy="46%" r="48%">
          <stop offset="0%" stop-color="rgba(255,255,255,0.10)" />
          <stop offset="100%" stop-color="rgba(255,255,255,0)" />
        </radialGradient>
      </defs>
      <rect width="600" height="470" fill="#181818" />
      <rect width="600" height="470" fill="url(#g)" />
      <rect width="600" height="470" fill="url(#glow)" />
      ${body}
    </svg>`,
  )}`;

const escapeXml = (s: string) =>
  s
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&apos;");

const wrapLines = (text: string, maxChars: number): string[] => {
  const words = text.split(/\s+/);
  const lines: string[] = [];
  let current = "";
  for (const word of words) {
    const candidate = current ? `${current} ${word}` : word;
    if (candidate.length > maxChars && current) {
      lines.push(current);
      current = word;
    } else {
      current = candidate;
    }
  }
  if (current) lines.push(current);
  return lines;
};

export const TRACK_SCHEMATICS: Record<number, string> = {
  // 01 Experimentation: loss convergence & candidate checkpoint graph
  0: svgUri(`
    <g stroke="rgba(255,255,255,0.16)" stroke-width="1">
      <rect x="332" y="42" width="240" height="386" fill="rgba(255,255,255,0.02)" />
      <line x1="332" y1="120" x2="572" y2="120" stroke-dasharray="3 4" />
      <line x1="332" y1="235" x2="572" y2="235" stroke-dasharray="3 4" />
      <line x1="332" y1="350" x2="572" y2="350" stroke-dasharray="3 4" />
      <line x1="412" y1="120" x2="412" y2="350" stroke-dasharray="3 4" />
      <line x1="492" y1="120" x2="492" y2="350" stroke-dasharray="3 4" />
    </g>
    <text x="348" y="72" fill="rgba(255,255,255,0.52)" font-family="sans-serif" font-size="11">Track 01 · Experimentation</text>
    <text x="348" y="94" fill="#ffffff" font-family="sans-serif" font-size="13" font-weight="600">Run Comparison &amp; Candidate</text>
    <path d="M 350 154 C 388 188, 420 278, 466 304 C 502 324, 534 328, 558 330" stroke="rgba(255,255,255,0.88)" stroke-width="1.8" />
    <path d="M 350 172 C 392 214, 428 292, 474 316 C 508 332, 534 336, 558 338" stroke="rgba(255,255,255,0.38)" stroke-width="1.2" stroke-dasharray="4 3" />
    <circle cx="492" cy="314" r="5" fill="#ffffff" />
    <circle cx="492" cy="314" r="12" stroke="rgba(255,255,255,0.45)" stroke-width="1" />
    <text x="348" y="384" fill="rgba(255,255,255,0.62)" font-family="monospace" font-size="10">run_84f2a · locked sha256:9f4c</text>
    <text x="348" y="406" fill="rgba(255,255,255,0.42)" font-family="sans-serif" font-size="10">01 Train · 02 Experiment · 03 Candidate</text>
  `),
  // 02 Verification: Quality Gate policy rules & pass matrix
  1: svgUri(`
    <g stroke="rgba(255,255,255,0.16)" stroke-width="1">
      <rect x="332" y="42" width="240" height="386" fill="rgba(255,255,255,0.02)" />
      <rect x="352" y="132" width="200" height="44" fill="rgba(255,255,255,0.03)" />
      <rect x="352" y="192" width="200" height="44" fill="rgba(255,255,255,0.03)" />
      <rect x="352" y="252" width="200" height="44" fill="rgba(255,255,255,0.03)" />
      <rect x="352" y="312" width="200" height="44" fill="rgba(255,255,255,0.06)" stroke="rgba(255,255,255,0.45)" />
    </g>
    <text x="348" y="72" fill="rgba(255,255,255,0.52)" font-family="sans-serif" font-size="11">Track 02 · Verification</text>
    <text x="348" y="94" fill="#ffffff" font-family="sans-serif" font-size="13" font-weight="600">Policy Gate Matrix</text>
    <text x="366" y="158" fill="rgba(255,255,255,0.78)" font-family="sans-serif" font-size="11">Eval Accuracy</text>
    <text x="506" y="158" fill="#ffffff" font-family="monospace" font-size="11">Pass</text>
    <text x="366" y="218" fill="rgba(255,255,255,0.78)" font-family="sans-serif" font-size="11">Latency P99</text>
    <text x="506" y="218" fill="#ffffff" font-family="monospace" font-size="11">Pass</text>
    <text x="366" y="278" fill="rgba(255,255,255,0.78)" font-family="sans-serif" font-size="11">Schema Parity</text>
    <text x="506" y="278" fill="#ffffff" font-family="monospace" font-size="11">Pass</text>
    <text x="366" y="338" fill="#ffffff" font-family="sans-serif" font-size="11" font-weight="600">Gate Verdict</text>
    <text x="492" y="338" fill="#ffffff" font-family="monospace" font-size="11">Signed</text>
    <text x="348" y="406" fill="rgba(255,255,255,0.42)" font-family="sans-serif" font-size="10">04 Quality Gate · gates.yaml</text>
  `),
  // 03 Release: cryptographic seal & channel promotion pointers
  2: svgUri(`
    <g stroke="rgba(255,255,255,0.16)" stroke-width="1">
      <rect x="332" y="42" width="240" height="386" fill="rgba(255,255,255,0.02)" />
      <polygon points="452,126 516,162 516,236 452,272 388,236 388,162" stroke="rgba(255,255,255,0.55)" fill="rgba(255,255,255,0.03)" />
      <polygon points="452,148 496,173 496,225 452,250 408,225 408,173" stroke="rgba(255,255,255,0.28)" />
      <line x1="364" y1="316" x2="540" y2="316" stroke="rgba(255,255,255,0.3)" />
      <circle cx="384" cy="316" r="4" fill="rgba(255,255,255,0.45)" />
      <circle cx="452" cy="316" r="4" fill="rgba(255,255,255,0.7)" />
      <circle cx="520" cy="316" r="5" fill="#ffffff" />
    </g>
    <text x="348" y="72" fill="rgba(255,255,255,0.52)" font-family="sans-serif" font-size="11">Track 03 · Release</text>
    <text x="348" y="94" fill="#ffffff" font-family="sans-serif" font-size="13" font-weight="600">Signed Release Receipt</text>
    <text x="424" y="203" fill="#ffffff" font-family="monospace" font-size="12">v2.4.0</text>
    <text x="364" y="340" fill="rgba(255,255,255,0.52)" font-family="sans-serif" font-size="10">Staging</text>
    <text x="434" y="340" fill="rgba(255,255,255,0.72)" font-family="sans-serif" font-size="10">Shadow</text>
    <text x="504" y="340" fill="#ffffff" font-family="sans-serif" font-size="10">Prod</text>
    <text x="348" y="406" fill="rgba(255,255,255,0.42)" font-family="sans-serif" font-size="10">05 Release · 06 Sign · 07 Promote</text>
  `),
  // 04 Deployment: ONNX export graph -> bundle -> canary split
  3: svgUri(`
    <g stroke="rgba(255,255,255,0.16)" stroke-width="1">
      <rect x="332" y="42" width="240" height="386" fill="rgba(255,255,255,0.02)" />
      <rect x="358" y="138" width="54" height="32" stroke="rgba(255,255,255,0.45)" />
      <rect x="444" y="138" width="102" height="32" stroke="rgba(255,255,255,0.6)" />
      <line x1="412" y1="154" x2="444" y2="154" stroke="rgba(255,255,255,0.65)" />
      <rect x="358" y="208" width="188" height="44" fill="rgba(255,255,255,0.03)" stroke="rgba(255,255,255,0.35)" />
      <rect x="358" y="286" width="188" height="14" stroke="rgba(255,255,255,0.28)" />
      <rect x="358" y="286" width="128" height="14" fill="rgba(255,255,255,0.85)" />
    </g>
    <text x="348" y="72" fill="rgba(255,255,255,0.52)" font-family="sans-serif" font-size="11">Track 04 · Deployment</text>
    <text x="348" y="94" fill="#ffffff" font-family="sans-serif" font-size="13" font-weight="600">ONNX &amp; Canary Rollout</text>
    <text x="372" y="158" fill="rgba(255,255,255,0.82)" font-family="monospace" font-size="10">PT</text>
    <text x="458" y="158" fill="#ffffff" font-family="monospace" font-size="10">ONNX Graph</text>
    <text x="370" y="234" fill="rgba(255,255,255,0.78)" font-family="sans-serif" font-size="11">OCI Serving Bundle</text>
    <text x="358" y="324" fill="rgba(255,255,255,0.72)" font-family="sans-serif" font-size="11">Canary Traffic Split</text>
    <text x="348" y="406" fill="rgba(255,255,255,0.42)" font-family="sans-serif" font-size="10">08 Export · 09 Package · 10 Deploy</text>
  `),
  // 05 Operations: telemetry waveform & drift threshold + instant rollback rail
  4: svgUri(`
    <g stroke="rgba(255,255,255,0.16)" stroke-width="1">
      <rect x="332" y="42" width="240" height="386" fill="rgba(255,255,255,0.02)" />
      <line x1="352" y1="168" x2="552" y2="168" stroke="rgba(255,255,255,0.32)" stroke-dasharray="4 4" />
      <line x1="352" y1="274" x2="552" y2="274" stroke="rgba(255,255,255,0.22)" />
    </g>
    <text x="348" y="72" fill="rgba(255,255,255,0.52)" font-family="sans-serif" font-size="11">Track 05 · Operations</text>
    <text x="348" y="94" fill="#ffffff" font-family="sans-serif" font-size="13" font-weight="600">Live Monitor &amp; Rollback</text>
    <path d="M 352 246 L 382 238 L 410 242 L 436 226 L 464 234 L 492 184 L 516 224 L 552 228" stroke="#ffffff" stroke-width="1.8" />
    <circle cx="492" cy="184" r="4.5" fill="#ffffff" />
    <circle cx="492" cy="184" r="11" stroke="rgba(255,255,255,0.5)" stroke-width="1" />
    <text x="352" y="156" fill="rgba(255,255,255,0.55)" font-family="sans-serif" font-size="10">SLA Threshold</text>
    <path d="M 526 322 L 382 322 M 382 322 L 392 315 M 382 322 L 392 329" stroke="rgba(255,255,255,0.75)" stroke-width="1.4" />
    <text x="382" y="346" fill="rgba(255,255,255,0.76)" font-family="sans-serif" font-size="11">Instant Signed Rollback</text>
    <text x="348" y="394" fill="rgba(255,255,255,0.42)" font-family="sans-serif" font-size="10">11 Predict · 12 Monitor</text>
    <text x="348" y="410" fill="rgba(255,255,255,0.42)" font-family="sans-serif" font-size="10">13 Alert · 14 Rollback</text>
  `),
};

export const buildStageSchematics = (
  stage: LifecycleStage,
  trackStages: readonly LifecycleStage[],
): readonly string[] => {
  const trackLabel = escapeXml(stage.track);
  const stageLabel = escapeXml(stage.label);
  const inLines = wrapLines(stage.inputArtifact, 26).slice(0, 2);
  const outLines = wrapLines(stage.outputArtifact, 26).slice(0, 2);
  const cmdLines = wrapLines(`$ ${stage.command}`, 28).slice(0, 3);

  const trackNodesSvg = trackStages
    .slice(0, 4)
    .map((s, idx) => {
      const y = 148 + idx * 44;
      const isCurrent = s.index === stage.index;
      return `
        <rect x="352" y="${y}" width="200" height="32" fill="${isCurrent ? "rgba(255,255,255,0.08)" : "rgba(255,255,255,0.02)"}" stroke="${isCurrent ? "rgba(255,255,255,0.65)" : "rgba(255,255,255,0.16)"}" stroke-width="1" />
        <text x="366" y="${y + 20}" fill="${isCurrent ? "#ffffff" : "rgba(255,255,255,0.62)"}" font-family="sans-serif" font-size="11">${escapeXml(s.code)} · ${escapeXml(s.label)}</text>
      `;
    })
    .join("");

  // When a track contains a single stage (e.g. 04 Quality Gate), fill the lower region cleanly with its I/O summary
  const singleStageFillSvg =
    trackStages.length <= 2
      ? `
      <rect x="352" y="${trackStages.length === 1 ? 196 : 242}" width="200" height="${trackStages.length === 1 ? 132 : 86}" fill="rgba(255,255,255,0.02)" stroke="rgba(255,255,255,0.14)" />
      <text x="366" y="${trackStages.length === 1 ? 220 : 264}" fill="rgba(255,255,255,0.48)" font-family="sans-serif" font-size="10">Produces</text>
      ${outLines
        .map(
          (l, i) =>
            `<text x="366" y="${(trackStages.length === 1 ? 242 : 284) + i * 18}" fill="#ffffff" font-family="sans-serif" font-size="11">${escapeXml(l)}</text>`,
        )
        .join("")}
      ${
        trackStages.length === 1
          ? `<text x="366" y="294" fill="rgba(255,255,255,0.48)" font-family="sans-serif" font-size="10">From input</text>
             ${inLines
               .map(
                 (l, i) =>
                   `<text x="366" y="${312 + i * 16}" fill="rgba(255,255,255,0.75)" font-family="sans-serif" font-size="10.5">${escapeXml(l)}</text>`,
               )
               .join("")}`
          : ""
      }
    `
      : "";

  // 01 Stage Overview schematic
  const overviewSvg = svgUri(`
    <g stroke="rgba(255,255,255,0.16)" stroke-width="1">
      <rect x="332" y="42" width="240" height="386" fill="rgba(255,255,255,0.02)" />
      <line x1="332" y1="114" x2="572" y2="114" />
      <line x1="332" y1="348" x2="572" y2="348" stroke-dasharray="3 4" />
    </g>
    <text x="348" y="72" fill="rgba(255,255,255,0.52)" font-family="sans-serif" font-size="11">Stage ${escapeXml(stage.code)} · ${trackLabel}</text>
    <text x="348" y="94" fill="#ffffff" font-family="sans-serif" font-size="13" font-weight="600">${stageLabel}</text>
    <text x="348" y="136" fill="rgba(255,255,255,0.48)" font-family="sans-serif" font-size="10">Track sequence</text>
    ${trackNodesSvg}
    ${singleStageFillSvg}
    <text x="348" y="376" fill="rgba(255,255,255,0.48)" font-family="sans-serif" font-size="10">Pipeline position</text>
    <text x="348" y="398" fill="#ffffff" font-family="sans-serif" font-size="12">Stage ${escapeXml(stage.code)} of 14 · ${trackLabel}</text>
  `);

  // 02 Execution Spec schematic
  const detailLines = wrapLines(stage.detail, 28).slice(0, 6);
  const detailTextSvg = detailLines
    .map(
      (line, idx) =>
        `<text x="352" y="${164 + idx * 22}" fill="rgba(255,255,255,0.85)" font-family="sans-serif" font-size="11">${escapeXml(line)}</text>`,
    )
    .join("");

  const specSvg = svgUri(`
    <g stroke="rgba(255,255,255,0.16)" stroke-width="1">
      <rect x="332" y="42" width="240" height="386" fill="rgba(255,255,255,0.02)" />
      <rect x="346" y="132" width="212" height="174" fill="rgba(255,255,255,0.025)" />
    </g>
    <text x="348" y="72" fill="rgba(255,255,255,0.52)" font-family="sans-serif" font-size="11">Stage ${escapeXml(stage.code)} · Specification</text>
    <text x="348" y="94" fill="#ffffff" font-family="sans-serif" font-size="13" font-weight="600">Execution Detail</text>
    ${detailTextSvg}
    <line x1="346" y1="340" x2="558" y2="340" stroke="rgba(255,255,255,0.22)" stroke-dasharray="3 3" />
    <text x="348" y="370" fill="rgba(255,255,255,0.48)" font-family="sans-serif" font-size="10">Verified transition</text>
    <text x="348" y="392" fill="rgba(255,255,255,0.88)" font-family="sans-serif" font-size="11">${stageLabel} · ${trackLabel}</text>
  `);

  // 03 Artifact Handoff schematic
  const ioSvg = svgUri(`
    <g stroke="rgba(255,255,255,0.16)" stroke-width="1">
      <rect x="332" y="42" width="240" height="386" fill="rgba(255,255,255,0.02)" />
      <rect x="352" y="136" width="200" height="72" fill="rgba(255,255,255,0.025)" stroke="rgba(255,255,255,0.3)" />
      <line x1="452" y1="208" x2="452" y2="256" stroke="rgba(255,255,255,0.65)" />
      <polyline points="446,248 452,256 458,248" stroke="rgba(255,255,255,0.8)" />
      <rect x="352" y="258" width="200" height="72" fill="rgba(255,255,255,0.05)" stroke="rgba(255,255,255,0.65)" />
    </g>
    <text x="348" y="72" fill="rgba(255,255,255,0.52)" font-family="sans-serif" font-size="11">Stage ${escapeXml(stage.code)} · Artifact Flow</text>
    <text x="348" y="94" fill="#ffffff" font-family="sans-serif" font-size="13" font-weight="600">Input → Output Handoff</text>
    <text x="364" y="156" fill="rgba(255,255,255,0.52)" font-family="sans-serif" font-size="10">Input artifact</text>
    ${inLines
      .map(
        (l, i) =>
          `<text x="364" y="${178 + i * 16}" fill="rgba(255,255,255,0.88)" font-family="sans-serif" font-size="11">${escapeXml(l)}</text>`,
      )
      .join("")}
    <text x="364" y="278" fill="rgba(255,255,255,0.6)" font-family="sans-serif" font-size="10">Output artifact</text>
    ${outLines
      .map(
        (l, i) =>
          `<text x="364" y="${300 + i * 16}" fill="#ffffff" font-family="sans-serif" font-size="11">${escapeXml(l)}</text>`,
      )
      .join("")}
    <text x="348" y="396" fill="rgba(255,255,255,0.45)" font-family="sans-serif" font-size="10">SHA-256 integrity preserved</text>
  `);

  // 04 Toolkit Command schematic
  const cliSvg = svgUri(`
    <g stroke="rgba(255,255,255,0.16)" stroke-width="1">
      <rect x="332" y="42" width="240" height="386" fill="rgba(255,255,255,0.02)" />
      <rect x="348" y="138" width="208" height="122" fill="#121212" stroke="rgba(255,255,255,0.36)" />
      <line x1="348" y1="162" x2="556" y2="162" stroke="rgba(255,255,255,0.16)" />
    </g>
    <text x="348" y="72" fill="rgba(255,255,255,0.52)" font-family="sans-serif" font-size="11">Stage ${escapeXml(stage.code)} · CLI</text>
    <text x="348" y="94" fill="#ffffff" font-family="sans-serif" font-size="13" font-weight="600">Command Interface</text>
    <text x="360" y="154" fill="rgba(255,255,255,0.52)" font-family="monospace" font-size="9.5">modelship ${escapeXml(stage.id)}</text>
    ${cmdLines
      .map(
        (l, i) =>
          `<text x="360" y="${188 + i * 18}" fill="#ffffff" font-family="monospace" font-size="10">${escapeXml(l)}</text>`,
      )
      .join("")}
    <rect x="348" y="290" width="208" height="44" fill="rgba(255,255,255,0.03)" stroke="rgba(255,255,255,0.22)" />
    <text x="362" y="316" fill="rgba(255,255,255,0.82)" font-family="sans-serif" font-size="10.5">${stageLabel} · ${trackLabel}</text>
    <text x="348" y="396" fill="rgba(255,255,255,0.45)" font-family="sans-serif" font-size="10">Reproducible execution receipt</text>
  `);

  return [overviewSvg, specSvg, ioSvg, cliSvg];
};
