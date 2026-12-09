export const HDFS_FEATURE_NAMES = [
  ...Array.from({ length: 21 }, (_, index) => `E${index + 1}`),
  ...Array.from({ length: 7 }, (_, index) => `E${index + 23}`)
];

export function isValidHdfsAnalysis(result) {
  return Boolean(
    result
    && typeof result.filename === "string"
    && Array.isArray(result.blocks)
    && Array.isArray(result.parsing_errors)
    && Array.isArray(result.incidents)
    && result.incidents.every((incident) => (
      incident
      && typeof incident.incident_id === "string"
      && typeof incident.block_id === "string"
      && Array.isArray(incident.events)
      && Array.isArray(incident.root_cause_candidates)
      && typeof incident.explanation === "string"
    ))
    && result.blocks.every((block) => (
      block
      && Array.isArray(block.excluded_event_ids)
      && Array.isArray(block.events)
      && typeof block.model_agreement === "string"
      && typeof block.model_eligible === "boolean"
      && typeof block.block_id === "string"
      && block.feature_counts
      && HDFS_FEATURE_NAMES.every((name) => Number.isInteger(block.feature_counts[name]))
      && (
        block.random_forest_prediction === null
        || ["Normal", "Anomaly"].includes(block.random_forest_prediction)
      )
      && (
        block.isolation_forest_prediction === null
        || ["Normal", "Anomaly"].includes(block.isolation_forest_prediction)
      )
    ))
    && Number.isInteger(result.total_blocks)
    && Number.isInteger(result.normal_blocks)
    && Number.isInteger(result.anomaly_blocks)
  );
}

export function formatHdfsTemplate(template) {
  return typeof template === "string"
    ? template.replaceAll("[*]", "…")
    : "Template unavailable";
}
