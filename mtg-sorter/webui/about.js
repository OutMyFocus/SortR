// Settings > About SortR: shows the running version and fills it into the feedback links,
// so a bug report says which version it came from without anyone having to look it up.
(() => {
  const ver = document.getElementById("aboutVer");
  if (!ver) return;
  const withVersion = (id, v) => {
    const a = document.getElementById(id);
    if (a) a.href += "&version=" + encodeURIComponent(v);
  };
  fetch("/api/me").then(r => {
    const v = r.headers.get("X-SortR-Version") || "unknown";
    ver.textContent = v;
    withVersion("fbBug", v);
    withVersion("fbIdea", v);
  }).catch(() => { ver.textContent = "unknown"; });
})();
