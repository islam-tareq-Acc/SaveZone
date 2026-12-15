// 1.9.6: apply saved UI language (shared i18n with the popup)
try {
  chrome.storage.local.get('sz_ui_lang', (res) => {
    const lang = res && res.sz_ui_lang === 'ar' ? 'ar' : 'en';
    if (typeof szApplyLang === 'function') szApplyLang(lang);
    // Re-render dynamic strings (table headers, counts) in the new language.
    if (typeof renderTable === 'function') renderTable();
  });
} catch (e) { }
let currentFormats = { video: [], audio: [] };
let allFormats = { video: [], audio: [] };
let currentTab = 'video';
let videoTitle = 'YouTube Video';
let videoId = null;
let sortColumn = 'quality';
let sortDirection = 'desc';
const API_BASE = 'http://127.0.0.1:18743';
const API_AUTH_TOKEN = 'savezone-local-2026';
const IS_WINDOWS_PLATFORM = /win/i.test(String(
  (typeof navigator !== 'undefined' && navigator.platform) || ''
));

function apiFetch(path, options = {}) {
  const headers = new Headers(options.headers || {});
  headers.set('X-SaveZone-Auth', API_AUTH_TOKEN);
  return fetch(`${API_BASE}${path}`, { ...options, headers });
}

function formatBytes(bytes) {
  if (bytes === 0) return '0 B';
  const k = 1024;
  const sizes = ['B', 'KB', 'MB', 'GB'];
  const i = Math.floor(Math.log(bytes) / Math.log(k));
  return parseFloat((bytes / Math.pow(k, i)).toFixed(1)) + ' ' + sizes[i];
}

function parseQueryString() {
  const params = new URLSearchParams(window.location.search);
  return {
    videoId: params.get('videoId'),
    title: params.get('title') || 'YouTube Video'
  };
}

function szFormatCount(n) {
  if (window.SZ_LANG === 'ar') {
    if (n === 1) return szT('formats_count_one');
    if (n === 2) return szT('formats_count_two');
    if (n >= 3 && n <= 10) return szT('formats_count_few');
    return szT('formats_count_many');
  }
  return n === 1 ? szT('formats_count_one') : szT('formats_count_many');
}

async function loadFormats() {
  const { videoId: vid, title } = parseQueryString();
  videoId = vid;
  videoTitle = title || 'YouTube Video';

  const titleEl = document.getElementById('videoTitle');
  if (titleEl) titleEl.textContent = videoTitle;

  try {
    const cacheKey = `yt_formats_v3_${videoId}`;
    let data;

    const cached = await chrome.storage.local.get(cacheKey);
    if (cached && cached[cacheKey]) {
      data = cached[cacheKey];
    } else {
      const res = await apiFetch(`/formats/${videoId}`);
      if (!res.ok) throw new Error(szT('no_formats_open_popup'));
      data = await res.json();
      await chrome.storage.local.set({ [cacheKey]: data });
    }

    allFormats.video = (data.video_formats_all || []).concat(data.video_formats || []);
    allFormats.audio = (data.audio_formats_all || []).concat(data.audio_formats || []);

    document.getElementById('loadingState').style.display = 'none';
    document.getElementById('tableWrapper').style.display = 'block';
    const fmtN = allFormats.video.length + allFormats.audio.length;
    document.getElementById('formatCount').textContent = `${fmtN} ${szFormatCount(fmtN)}`;

    renderTable();
  } catch (err) {
    document.getElementById('loadingState').style.display = 'none';
    document.getElementById('errorState').style.display = 'block';
    // Same rule as the popup: if the engine is not there, say that and name
    // the script, instead of printing "Failed to fetch".
    const raw = String((err && err.message) || '');
    const offline = /failed to fetch|networkerror|unreachable|did not answer|load failed/i.test(raw);
    document.getElementById('errorState').textContent = offline
      ? szT(IS_WINDOWS_PLATFORM ? 'engine_offline_action' : 'engine_offline_action_unix')
      : (raw.replace(/https?:\/\/\S+/g, '').trim() || szT('err_loading_formats'));
  }
}

function renderTable() {
  const formats = currentTab === 'video' ? allFormats.video : allFormats.audio;
  const searchTerm = document.getElementById('searchInput').value.toLowerCase();
  const filterHasSize = document.getElementById('filterHasSize').checked;
  const filterHasAudio = document.getElementById('filterHasAudio').checked;

  let filtered = formats.filter(f => {
    if (searchTerm) {
      const q = (f.quality_label || '').toLowerCase();
      const c = (f.vcodec || f.acodec || '').toLowerCase();
      const id = (f.format_id || '').toLowerCase();
      if (!q.includes(searchTerm) && !c.includes(searchTerm) && !id.includes(searchTerm)) {
        return false;
      }
    }
    if (filterHasSize && !f.filesize) return false;
    if (filterHasAudio && currentTab === 'video' && !f.has_audio) return false;
    return true;
  });

  const sortPriority = { 'av01': 4, 'vp9': 3, 'avc': 2 };
  const parseResolution = (q) => {
    if (!q) return 0;
    const match = q.match(/(\d+)/);
    return match ? parseInt(match[1]) : 0;
  };

  filtered.sort((a, b) => {
    let aVal, bVal;
    switch (sortColumn) {
      case 'id':
        aVal = parseInt(a.format_id) || 0;
        bVal = parseInt(b.format_id) || 0;
        break;
      case 'quality':
        aVal = parseResolution(a.quality_label);
        bVal = parseResolution(b.quality_label);
        if (aVal === bVal) {
          aVal = sortPriority[a.vcodec] || 0;
          bVal = sortPriority[b.vcodec] || 0;
        }
        break;
      case 'fps':
        aVal = a.fps || 0;
        bVal = b.fps || 0;
        break;
      case 'bitrate':
        aVal = a.abr || 0;
        bVal = b.abr || 0;
        break;
      case 'codec':
        aVal = a.vcodec || a.acodec || '';
        bVal = b.vcodec || b.acodec || '';
        break;
      case 'size':
        aVal = a.filesize || 0;
        bVal = b.filesize || 0;
        break;
      case 'container':
        aVal = a.ext || '';
        bVal = b.ext || '';
        break;
      case 'audio':
        aVal = a.has_audio ? 1 : 0;
        bVal = b.has_audio ? 1 : 0;
        break;
      default:
        aVal = 0; bVal = 0;
    }
    if (typeof aVal === 'string') {
      return sortDirection === 'asc' ? aVal.localeCompare(bVal) : bVal.localeCompare(aVal);
    }
    return sortDirection === 'asc' ? aVal - bVal : bVal - aVal;
  });

  const thead = document.getElementById('tableHead');
  const tbody = document.getElementById('tableBody');

  const isVideo = currentTab === 'video';
  const cols = [
    { key: 'id', label: 'ID' },
    { key: 'quality', label: szT('col_quality') },
    { key: isVideo ? 'fps' : 'bitrate', label: isVideo ? szT('col_fps') : szT('col_bitrate') },
    { key: 'codec', label: szT('col_codec') },
    { key: 'size', label: szT('col_size') },
    { key: 'container', label: szT('col_container') },
    { key: 'audio', label: szT('col_audio') },
    { key: '', label: '' }
  ];

  thead.innerHTML = `<tr>${cols.map(c => c.key ? `<th class="sortable" data-col="${c.key}">${c.label} ${sortColumn === c.key ? (sortDirection === 'asc' ? '↑' : '↓') : ''}</th>` : '<th></th>').join('')}</tr>`;

  thead.querySelectorAll('th.sortable').forEach(th => {
    th.addEventListener('click', () => {
      const col = th.dataset.col;
      if (sortColumn === col) {
        sortDirection = sortDirection === 'asc' ? 'desc' : 'asc';
      } else {
        sortColumn = col;
        sortDirection = 'desc';
      }
      renderTable();
    });
  });

  tbody.innerHTML = filtered.map(f => {
    const isAv1 = f.vcodec?.startsWith('av01');
    const isVp9 = f.vcodec?.startsWith('vp9');
    const isAvc = f.vcodec?.startsWith('avc');
    const isOpus = f.acodec?.startsWith('opus');
    const isAac = f.acodec?.startsWith('aac');

    const codecClass = isAv1 ? 'badge-av1' : isVp9 ? 'badge-vp9' : isAvc ? 'badge-avc' : isOpus ? 'badge-opus' : '';
    const codecText = f.vcodec || f.acodec || '-';

    const hdrBadge = f.hdr === 'HDR' ? '<span class="badge badge-hdr">HDR</span>' : '';

    const audioBadge = f.has_audio
      ? '<span class="badge badge-audio">🔊</span>'
      : (isVideo && f.acodec ? `<span class="badge" style="background:rgba(100,116,139,0.12);color:#94A3B8;">${f.acodec}</span>` : '');

    const container = f.ext?.toUpperCase() || '-';
    const sizeStr = f.filesize ? formatBytes(f.filesize) : '-';

    const fpsOrBitrate = isVideo
      ? (f.fps ? `${f.fps}fps` : '-')
      : (f.abr ? `${f.abr}kbps` : '-');

    return `
      <tr>
        <td class="col-id">${f.format_id}</td>
        <td class="col-quality">${f.quality_label || '-'}${hdrBadge}</td>
        <td class="col-fps">${fpsOrBitrate}</td>
        <td><span class="badge ${codecClass}">${codecText}</span></td>
        <td class="col-size">${sizeStr}</td>
        <td>${container}</td>
        <td>${audioBadge}</td>
        <td>
          <button class="adv-dl-btn" data-id="${f.format_id}" data-ext="${f.ext}" data-label="${f.quality_label || 'video'}">
            <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
              <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/>
              <polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/>
            </svg>
            ${szT('download_word')}
          </button>
        </td>
      </tr>
    `;
  }).join('');

  document.querySelectorAll('.adv-dl-btn').forEach(btn => {
    btn.addEventListener('click', async () => {
      const formatId = btn.dataset.id;
      const ext = btn.dataset.ext;
      const label = btn.dataset.label;

      const safeTitle = saveZoneSafeTitle(videoTitle);
      const filename = `${safeTitle} - ${label}.${ext}`;
      
      // Check if file exists first
      try {
        const checkRes = await apiFetch(`/check_file_exists?filename=${encodeURIComponent(filename)}`);
        const checkData = await checkRes.json();
        
        if (checkData.exists) {
          const proceed = confirm('⚠️ ' + szT('file_exists_msg').replace('{name}', filename).replace('{new}', checkData.new_filename) + '\n\n' + szT('click_ok_cancel'));
          if (!proceed) return;
        }
      } catch (e) {
        // Server might not be running, proceed anyway
      }

      chrome.runtime.sendMessage({
        type: 'DOWNLOAD_VIDEO',
        videoId: videoId,
        formatId: formatId,
        title: `${label}.${ext}`,
        filename: filename
      }, (response) => {
        if (response && response.status === 'already_exists') {
          alert(szT('already_downloaded'));
        } else if (response && response.renamed_old) {
          alert(szT('renamed_old'));
        } else {
          btn.classList.add('done');
          btn.innerHTML = szT('done_check');
        }
      });
    });
  });
}

document.addEventListener('DOMContentLoaded', () => {
  loadFormats();

  document.querySelectorAll('.adv-tab').forEach(tab => {
    tab.addEventListener('click', () => {
      document.querySelectorAll('.adv-tab').forEach(t => t.classList.remove('active'));
      tab.classList.add('active');
      currentTab = tab.dataset.tab;
      renderTable();
    });
  });

  document.getElementById('searchInput').addEventListener('input', renderTable);
  document.getElementById('filterHasSize').addEventListener('change', renderTable);
  document.getElementById('filterHasAudio').addEventListener('change', renderTable);
});
