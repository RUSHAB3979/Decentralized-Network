// Projects: files that stay in storage, and the jobs made from them.

import { renderRequest } from './renderApi';

const project = (id) => `/projects/${encodeURIComponent(id)}`;
const file = (id) => `/project-files/${encodeURIComponent(id)}`;
const send = (path, method, body) => renderRequest(path, {
  method,
  ...(body ? { body: JSON.stringify(body) } : {}),
});

export const listProjects = () => renderRequest('/projects');
export const getProject = (id) => renderRequest(project(id));
export const createProject = (name) => send('/projects', 'POST', { name });
export const renameProject = (id, name) => send(project(id), 'PATCH', { name });

export const addProjectFile = (id, payload) => send(`${project(id)}/files`, 'POST', payload);
export const getProjectFile = (id) => renderRequest(file(id));
export const newProjectFileUrl = (id) => send(`${file(id)}/upload-url`, 'POST');
export const confirmProjectFile = (id) => send(`${file(id)}/uploaded`, 'POST');
export const deleteProjectFile = (id) => send(file(id), 'DELETE');

// Both start work at once. The same request_id returns the same job, so a
// retry after a lost reply never starts, or charges for, a second one.
export const renderProjectFile = (id, payload) => send(`${file(id)}/render`, 'POST', payload);
export const convertProjectFile = (id, payload) => send(`${file(id)}/convert`, 'POST', payload);

// Storage deletes in batches, so this asks again until nothing is left. It
// throws if storage refuses; the project then stays in the "deleting" state.
export async function deleteProject(id, onProgress) {
  let left = Infinity;
  while (left > 0) {
    const result = await renderRequest(project(id), { method: 'DELETE', timeoutMs: 120_000 });
    if (result.objects_left >= left) throw new Error('The deletion is not making progress. Try again later.');
    left = result.objects_left;
    onProgress?.(left);
  }
}
