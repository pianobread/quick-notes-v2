import type { ComponentAdapter } from '../adapter';

/** Adapters are loaded lazily so a page only downloads the editor it was asked for. */
const registry: Record<string, () => Promise<ComponentAdapter>> = {
  chemistry: async () => (await import('./chemistry')).createChemistryAdapter(),
  diagram: async () => (await import('./diagram')).createDiagramAdapter(),
};

export async function createAdapter(component: string): Promise<ComponentAdapter> {
  const factory = registry[component];
  if (!factory) throw new Error(`unknown component type: ${component}`);
  return factory();
}
