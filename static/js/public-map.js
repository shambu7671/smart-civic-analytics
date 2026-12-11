let publicMap, publicLayer, publicHeat;
let publicMapRequest = 0;

async function loadPublicMap() {
  const requestId = ++publicMapRequest;
  const category = document.getElementById('public-category')?.value || 'all';
  const query = new URLSearchParams({ category }).toString();
  const heatToggle = document.getElementById('public-heat');

  try {
    const response = await api(`/api/public/map/issues?${query}`);
    if (requestId !== publicMapRequest) return;

    if (!publicLayer) publicLayer = L.layerGroup().addTo(publicMap);
    publicLayer.clearLayers();
    response.data.forEach((issue) => {
      L.marker([issue.latitude, issue.longitude])
        .addTo(publicLayer)
        .bindPopup(`<b>${esc(issue.issue_code)}</b><br>${esc(issue.category)}<br>Reports: ${issue.report_count}<br>${priorityBadge(issue.priority_level)} ${statusBadge(issue.status)}`);
    });

    if (heatToggle?.checked) {
      if (typeof L.heatLayer !== 'function') {
        throw new Error('The heatmap plugin did not load. Refresh the page and try again.');
      }
      const heatResponse = await api(`/api/public/map/heatmap?${query}`);
      if (requestId !== publicMapRequest || !heatToggle.checked) return;
      if (publicHeat) publicMap.removeLayer(publicHeat);
      publicHeat = L.heatLayer(heatResponse.data, { radius: 25, blur: 18, maxZoom: 17 }).addTo(publicMap);
    } else if (publicHeat) {
      publicMap.removeLayer(publicHeat);
      publicHeat = null;
    }
  } catch (error) {
    if (requestId !== publicMapRequest) return;
    if (heatToggle?.checked && typeof L.heatLayer !== 'function') heatToggle.checked = false;
    showAlert(error.message || 'Could not load public map data.', 'danger');
  }
}

document.addEventListener('DOMContentLoaded', () => {
  if (!document.getElementById('public-map')) return;

  publicMap = L.map('public-map').setView([18.5204, 73.8567], 12);
  L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
    attribution: '© OpenStreetMap contributors',
  }).addTo(publicMap);
  document.getElementById('public-category')?.addEventListener('change', loadPublicMap);
  document.getElementById('public-heat')?.addEventListener('change', loadPublicMap);
  loadPublicMap();
});
