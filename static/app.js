const statusEl = document.getElementById("status");
const resultEl = document.getElementById("result");
const resultBody = document.getElementById("result-body");

function formatBytes(n) {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / (1024 * 1024)).toFixed(2)} MB`;
}

function showResult(html) {
  resultEl.hidden = false;
  resultBody.innerHTML = html;
}

function wireDrops(root = document) {
  root.querySelectorAll(".drop").forEach((drop) => {
    const input = drop.querySelector('input[type="file"]');
    const label = drop.querySelector("span");
    const base = label.textContent;

    const refresh = () => {
      if (input.files && input.files[0]) {
        drop.classList.add("has-file");
        label.textContent = input.files[0].name;
      } else {
        drop.classList.remove("has-file");
        label.textContent = base;
      }
    };

    input.addEventListener("change", refresh);
    ["dragenter", "dragover"].forEach((ev) => {
      drop.addEventListener(ev, (e) => {
        e.preventDefault();
        drop.classList.add("drag");
      });
    });
    ["dragleave", "drop"].forEach((ev) => {
      drop.addEventListener(ev, (e) => {
        e.preventDefault();
        drop.classList.remove("drag");
      });
    });
    drop.addEventListener("drop", (e) => {
      if (e.dataTransfer.files?.length) {
        input.files = e.dataTransfer.files;
        refresh();
      }
    });
  });
}

document.querySelectorAll(".tab").forEach((tab) => {
  tab.addEventListener("click", () => {
    document.querySelectorAll(".tab").forEach((t) => t.classList.remove("active"));
    document.querySelectorAll(".panel").forEach((p) => p.classList.remove("active"));
    tab.classList.add("active");
    document.getElementById(`panel-${tab.dataset.panel}`).classList.add("active");
  });
});

document.querySelectorAll("form.job").forEach((form) => {
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const endpoint = form.dataset.endpoint;
    const btn = form.querySelector('button[type="submit"]');
    const fd = new FormData(form);
    btn.disabled = true;
    const prev = btn.textContent;
    btn.textContent = "Working…";
    showResult(`<div class="meta">Running ${endpoint}…</div>`);

    try {
      const res = await fetch(endpoint, { method: "POST", body: fd });
      if (res.status === 401) {
        window.location.href = "/login";
        return;
      }
      const data = await res.json();
      if (!res.ok || data.error) {
        showResult(
          `<div class="error">${escapeHtml(data.error || res.statusText)}</div>` +
            (data.command ? `<div class="cmd">${escapeHtml(data.command)}</div>` : "")
        );
        return;
      }

      let html = "";
      if (data.command) {
        html += `<div class="cmd">${escapeHtml(data.command)}</div>`;
      }
      if (data.file) {
        html += `<div class="file-card">
          <div>
            <strong>${escapeHtml(data.file.name)}</strong>
            <div class="meta">${formatBytes(data.file.size)}</div>
          </div>
          <a href="${escapeHtml(data.file.url)}" download>Download</a>
        </div>`;
      }
      if (data.probe) {
        html += `<pre class="probe">${escapeHtml(JSON.stringify(data.probe, null, 2))}</pre>`;
      }
      showResult(html || `<div class="meta">Done.</div>`);
    } catch (err) {
      showResult(`<div class="error">${escapeHtml(err.message)}</div>`);
    } finally {
      btn.disabled = false;
      btn.textContent = prev;
    }
  });
});

function escapeHtml(s) {
  return String(s)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

wireDrops();

fetch("/api/health")
  .then((r) => {
    if (r.status === 401) {
      window.location.href = "/login";
      throw new Error("PIN required");
    }
    return r.json();
  })
  .then((data) => {
    if (data.ok) {
      statusEl.textContent = data.ffmpeg;
      statusEl.classList.add("ok");
    } else {
      statusEl.textContent = data.error || "ffmpeg missing";
      statusEl.classList.add("bad");
    }
  })
  .catch(() => {
    statusEl.textContent = "Cannot reach server";
    statusEl.classList.add("bad");
  });
