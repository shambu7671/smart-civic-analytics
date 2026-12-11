let civicMap, civicLayer, heatLayer;
let civicMapRequest = 0;

function civicMapFilters() {
  const params = new URLSearchParams();
  ['category', 'priority', 'status', 'days'].forEach((name) => {
    const value = document.getElementById(`filter-${name}`)?.value;
    if (value) params.set(name, value);
  });

  if (document.getElementById('filter-days')?.value === 'custom') {
    const start = document.getElementById('filter-start')?.value;
    const end = document.getElementById('filter-end')?.value;
    if (start) params.set('start_date', start);
    if (end) params.set('end_date', end);
  }

  return params.toString();
}

function updateCustomDateFilters() {
  const custom = document.getElementById('filter-days')?.value === 'custom';
  document.getElementById('filter-start')?.classList.toggle('d-none', !custom);
  document.getElementById('filter-end')?.classList.toggle('d-none', !custom);
}

async function loadCivicMap() {
  const requestId = ++civicMapRequest;
  const query = civicMapFilters();
  const heatToggle = document.getElementById('heat-toggle');

  try {
    const response = await api(`/api/map/issues?${query}`);
    if (requestId !== civicMapRequest) return;

    if (!civicLayer) civicLayer = L.layerGroup().addTo(civicMap);
    civicLayer.clearLayers();
    response.data.forEach((issue) => {
      L.marker([issue.latitude, issue.longitude])
        .addTo(civicLayer)
        .bindPopup(`<b>${esc(issue.issue_code)}</b><br>${esc(issue.category)}<br>Reports: ${issue.report_count}<br>${priorityBadge(issue.priority_level)} ${statusBadge(issue.status)}<br><a href="/admin/issues/${issue.id}">View details</a>`);
    });

    if (heatToggle?.checked) {
      if (typeof L.heatLayer !== 'function') {
        throw new Error('The heatmap plugin did not load. Refresh the page and try again.');
      }
      const heatResponse = await api(`/api/map/heatmap?${query}`);
      if (requestId !== civicMapRequest || !heatToggle.checked) return;
      if (heatLayer) civicMap.removeLayer(heatLayer);
      heatLayer = L.heatLayer(heatResponse.data, { radius: 25, blur: 18, maxZoom: 17 }).addTo(civicMap);
    } else if (heatLayer) {
      civicMap.removeLayer(heatLayer);
      heatLayer = null;
    }
  } catch (error) {
    if (requestId !== civicMapRequest) return;
    if (heatToggle?.checked && typeof L.heatLayer !== 'function') heatToggle.checked = false;
    showAlert(error.message || 'Could not load civic map data.', 'danger');
  }
}

document.addEventListener('DOMContentLoaded', () => {
  if (!document.getElementById('civic-map')) return;

  civicMap = L.map('civic-map').setView([18.5204, 73.8567], 12);
  L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
    attribution: '© OpenStreetMap contributors',
  }).addTo(civicMap);

  ['category', 'priority', 'status', 'start', 'end'].forEach((name) => {
    document.getElementById(`filter-${name}`)?.addEventListener('change', loadCivicMap);
  });
  document.getElementById('filter-days')?.addEventListener('change', () => {
    updateCustomDateFilters();
    loadCivicMap();
  });
  document.getElementById('heat-toggle')?.addEventListener('change', loadCivicMap);
  updateCustomDateFilters();
  loadCivicMap();
});
