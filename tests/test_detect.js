// The page detector: find media URLs on a page the user enabled, and offer
// one download. No media means no button.
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const root = require('./paths').extension;
const source = fs.readFileSync(path.join(root, 'detect.js'), 'utf8');

let pass = 0;
function ok(cond, name) {
  if (cond) { pass++; } else { console.log('FAIL:', name); process.exitCode = 1; }
}

const sandbox = { console };
vm.createContext(sandbox);
vm.runInContext(source, sandbox, { filename: 'detect.js' });
const Detect = sandbox.SaveZoneDetect;

function docWith(map) {
  return {
    querySelector: (selector) => (map.selectors && map.selectors[selector]) || null,
    querySelectorAll: (selector) => (map.all && map.all[selector]) || [],
  };
}

// 1. Open Graph and Twitter cards.
{
  const found = Detect.findMediaCandidates(docWith({
    selectors: {
      'meta[property="og:video"]': { content: 'https://cdn.example/og.mp4' },
      'meta[name="twitter:player:stream"]': { content: 'https://cdn.example/tw.mp4' },
    },
  }));
  ok(found.includes('https://cdn.example/og.mp4'), 'the og:video URL is found');
  ok(found.includes('https://cdn.example/tw.mp4'), 'the twitter stream URL is found');
}

// 2. Real video and audio elements, including <source> children.
{
  const found = Detect.findMediaCandidates(docWith({
    all: {
      'video[src]': [{ src: 'https://cdn.example/clip.webm' }],
      'video source[src]': [
        { src: 'https://cdn.example/a.mp4' },
        { src: 'https://cdn.example/b.mp4' },
      ],
      'audio[src], audio source[src]': [{ src: 'https://cdn.example/sound.mp3' }],
    },
  }));
  ok(found.includes('https://cdn.example/clip.webm'), 'a video src is found');
  ok(found.includes('https://cdn.example/a.mp4'), 'a source child is found');
  ok(found.filter((u) => u === 'https://cdn.example/b.mp4').length === 1,
     'a URL appears once');
  ok(found.includes('https://cdn.example/sound.mp3'), 'an audio src is found');
}

// 3. Plain links to media files, with a query string.
{
  const found = Detect.findMediaCandidates(docWith({
    all: {
      'a[href]': [
        { href: 'https://cdn.example/file.mp4?token=1', getAttribute: () => '/file.mp4?token=1' },
        { href: 'https://cdn.example/page.html', getAttribute: () => '/page.html' },
      ],
    },
  }));
  ok(found.includes('https://cdn.example/file.mp4?token=1'), 'a media link is found');
  ok(!found.includes('https://cdn.example/page.html'), 'a page link is not media');
}

// 4. Blob and data URLs cannot be fetched by the engine.
{
  const found = Detect.findMediaCandidates(docWith({
    all: {
      'video[src]': [{ src: 'blob:https://example.com/1234' }],
      'a[href]': [{ href: 'data:video/mp4;base64,AAAA', getAttribute: () => '' }],
    },
  }));
  ok(found.length === 0, 'blob: and data: URLs are not offered');
}

// 5. A page with nothing on it.
{
  ok(Detect.findMediaCandidates(docWith({})).length === 0, 'an empty page has nothing');
  ok(Detect.findMediaCandidates(null).length === 0, 'no document means nothing');
}

if (process.exitCode) console.log('FAILED');
else console.log(`ok ${pass} checks`);
