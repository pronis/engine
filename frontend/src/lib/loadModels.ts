import { fetchModelListing } from './api';
import { useAppStore } from './store';
import type { ModelInfo } from '../types';

/** Lists the models and the door's media block together, so neither goes stale alone. */
export async function loadModels(): Promise<ModelInfo[]> {
  const listing = await fetchModelListing();
  const store = useAppStore.getState();
  store.setModels(listing.models);
  store.setMedia(listing.media);
  return listing.models;
}
