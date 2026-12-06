import type { SkillEdge, SkillSummary } from "../types";

export interface DagNodeLayout {
  skill: SkillSummary;
  layer: number;
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface DagEdgeLayout {
  from: DagNodeLayout;
  to: DagNodeLayout;
}

export interface DagGraphLayout {
  nodes: DagNodeLayout[];
  edges: DagEdgeLayout[];
  width: number;
  height: number;
}

const NODE_WIDTH = 200;
const NODE_HEIGHT = 64;
const LAYER_GAP_X = 64;
const ROW_GAP_Y = 24;
const PADDING = 24;

export function computeDagLayout(
  skills: SkillSummary[],
  edges: SkillEdge[],
): DagGraphLayout {
  if (skills.length === 0) {
    return { nodes: [], edges: [], width: 400, height: 180 };
  }

  const byId = new Map(skills.map((s) => [s.skill_id, s]));
  const prereqs = new Map<string, string[]>();

  for (const s of skills) {
    const valid = s.prerequisite_ids.filter((id) => byId.has(id));
    prereqs.set(s.skill_id, [...valid]);
  }
  for (const edge of edges) {
    if (byId.has(edge.from_skill_id) && byId.has(edge.to_skill_id)) {
      const list = prereqs.get(edge.to_skill_id) ?? [];
      if (!list.includes(edge.from_skill_id)) {
        list.push(edge.from_skill_id);
        prereqs.set(edge.to_skill_id, list);
      }
    }
  }

  const layerMemo = new Map<string, number>();
  const visiting = new Set<string>();

  const getLayer = (skillId: string): number => {
    const cached = layerMemo.get(skillId);
    if (cached !== undefined) return cached;
    if (visiting.has(skillId)) return 0; // Defensive guard against malformed cycles
    visiting.add(skillId);
    const deps = prereqs.get(skillId) ?? [];
    let maxParent = -1;
    for (const dep of deps) {
      maxParent = Math.max(maxParent, getLayer(dep));
    }
    visiting.delete(skillId);
    const layer = maxParent + 1;
    layerMemo.set(skillId, layer);
    return layer;
  };

  const layers = new Map<number, SkillSummary[]>();
  for (const skill of [...skills].sort((a, b) => a.skill_id.localeCompare(b.skill_id))) {
    const layer = getLayer(skill.skill_id);
    const bucket = layers.get(layer) ?? [];
    bucket.push(skill);
    layers.set(layer, bucket);
  }

  const sortedLayerKeys = [...layers.keys()].sort((a, b) => a - b);
  const maxRows = Math.max(...sortedLayerKeys.map((k) => (layers.get(k) ?? []).length), 1);
  const nodeMap = new Map<string, DagNodeLayout>();
  const nodes: DagNodeLayout[] = [];

  for (const layerIdx of sortedLayerKeys) {
    const bucket = layers.get(layerIdx) ?? [];
    for (let rowIdx = 0; rowIdx < bucket.length; rowIdx += 1) {
      const skill = bucket[rowIdx];
      const layout: DagNodeLayout = {
        skill,
        layer: layerIdx,
        x: PADDING + layerIdx * (NODE_WIDTH + LAYER_GAP_X),
        y: PADDING + rowIdx * (NODE_HEIGHT + ROW_GAP_Y),
        width: NODE_WIDTH,
        height: NODE_HEIGHT,
      };
      nodeMap.set(skill.skill_id, layout);
      nodes.push(layout);
    }
  }

  const edgeLayouts: DagEdgeLayout[] = [];
  const seenEdges = new Set<string>();
  for (const skill of skills) {
    const toNode = nodeMap.get(skill.skill_id);
    if (!toNode) continue;
    for (const depId of prereqs.get(skill.skill_id) ?? []) {
      const fromNode = nodeMap.get(depId);
      const key = `${depId}->${skill.skill_id}`;
      if (fromNode && !seenEdges.has(key)) {
        seenEdges.add(key);
        edgeLayouts.push({ from: fromNode, to: toNode });
      }
    }
  }

  const numLayers = sortedLayerKeys.length;
  const width = PADDING * 2 + numLayers * NODE_WIDTH + Math.max(0, numLayers - 1) * LAYER_GAP_X;
  const height = PADDING * 2 + maxRows * NODE_HEIGHT + Math.max(0, maxRows - 1) * ROW_GAP_Y;

  return { nodes, edges: edgeLayouts, width, height };
}
