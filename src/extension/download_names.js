// Shared Windows-safe title handling. Keep Arabic and other Unicode characters.
function saveZoneSafeTitle(value) {
  let title = String(value || 'YouTube Video')
    .replace(/[\\/:*?"<>|\x00-\x1f]/g, '_')
    .trim()
    .replace(/[. ]+$/g, '');
  let shortened = '';
  for (const character of title) {
    if (shortened.length + character.length > 120) break;
    shortened += character;
  }
  title = shortened.replace(/[. ]+$/g, '');
  if (/^(con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?$/i.test(title)) {
    title = '_' + title;
  }
  return title || 'YouTube Video';
}
