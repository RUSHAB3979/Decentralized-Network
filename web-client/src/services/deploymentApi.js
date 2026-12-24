// A customer's own machine for one model.

import { renderRequest } from './renderApi';

export const listCatalog = () => renderRequest('/model-catalog');
export const listDeployments = () => renderRequest('/deployments');
export const startDeployment = (model, maxMinutes) => renderRequest('/deployments', {
  method: 'POST', body: JSON.stringify({ model, max_minutes: maxMinutes }),
});
export const stopDeployment = (id) => renderRequest(`/deployments/${encodeURIComponent(id)}`, { method: 'DELETE' });
