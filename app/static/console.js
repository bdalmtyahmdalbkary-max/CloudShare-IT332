/* CloudShare console client.
   Vanilla ES2020 on purpose: the deliverable runs inside a slim Python image on
   an EC2 host, so there is no bundler, no framework and no second build step.
   The page polls one aggregate endpoint and renders what the cluster reports. */

(function () {
  "use strict";

  const cfg = window.CLOUDSHARE || {};
  const POLL_MS = 2000;

  const $ = (id) => document.getElementById(id);
  const el = {
    leaderId: $("leader-id"),
    leaderTerm: $("leader-term"),
    electionState: $("election-state"),
    verdict: $("verdict"),
    nodes: $("nodes"),
    log: $("log"),
    clock: $("clock"),
    storageDot: $("storage-dot"),
    storageText: $("storage-text"),
    storageChip: $("storage-chip"),
    objects: $("objects"),
    footer: $("footer-status"),
    form: $("upload-form"),
    input: $("file-input"),
    progress: $("progress"),
    progressBar: $("progress-bar"),
    result: $("upload-result"),
    proof: $("proof"),
    download: $("p-download"),
    note: $("p-note"),
  };

  const bytes = (n) => {
    if (n === null || n === undefined) return "—";
    if (n < 1024) return n + " B";
    if (n < 1048576) return (n / 1024).toFixed(1) + " KB";
    return (n / 1048576).toFixed(1) + " MB";
  };

  const clock = (ts) => {
    if (!ts) return "—";
    return new Date(ts * 1000).toLocaleTimeString([], { hour12: false });
  };

  function setResult(message, tone) {
    el.result.textContent = message;
    el.result.className = "result" + (tone ? " " + tone : "");
  }

  /* ---------- cluster rendering ---------- */

  function renderCluster(cluster) {
    const local = cluster.local;
    el.leaderId.textContent = cluster.split_brain
      ? (local.leader_id || "—") + " (disputed)"
      : local.leader_id || "—";
    el.leaderTerm.textContent = local.term;
    el.electionState.textContent = local.election_state;

    const leaderIsLocal = local.leader_id === local.node_id && local.role === "leader";
    el.verdict.className = "verdict" + (cluster.split_brain ? " is-alert" : leaderIsLocal ? " is-leader" : "");

    el.nodes.replaceChildren();
    const nodes = [...cluster.nodes].sort((a, b) => (b.priority || 0) - (a.priority || 0));
    for (const node of nodes) {
      const row = document.createElement("div");
      const isLeader = node.node_id === cluster.local.leader_id && node.reachable;
      row.className =
        "node" + (isLeader ? " is-leader" : "") + (node.reachable ? "" : " is-dead");

      const dot = document.createElement("span");
      dot.className = "dot " + (node.reachable ? (isLeader ? "live" : "wait") : "bad");

      const name = document.createElement("div");
      const nm = document.createElement("span");
      nm.className = "nm";
      nm.textContent = node.node_id;
      name.append(nm);
      if (node.is_local) {
        const tag = document.createElement("span");
        tag.className = "tag";
        tag.textContent = "  self";
        name.append(tag);
      }

      const prio = document.createElement("div");
      prio.className = "cell";
      prio.textContent = "priority " + (node.priority ?? "?");

      const role = document.createElement("div");
      role.className = "cell role";
      role.textContent = isLeader ? "coordinator" : node.role;

      const term = document.createElement("div");
      term.className = "cell";
      term.textContent = node.reachable
        ? "term " + node.term
        : "unreachable";

      row.append(dot, name, prio, role, term);
      el.nodes.append(row);
    }

    el.log.replaceChildren();
    if (!cluster.messages.length) {
      const empty = document.createElement("li");
      empty.className = "empty";
      empty.textContent = "No coordination frames yet.";
      el.log.append(empty);
    }
    for (const message of cluster.messages) {
      const item = document.createElement("li");
      item.dataset.kind = message.kind;
      const kind = document.createElement("span");
      kind.className = "kind";
      kind.textContent = message.kind;
      const detail = document.createElement("span");
      detail.className = "detail";
      detail.textContent =
        `${message.sender} → ${message.recipient}` + (message.detail ? ` · ${message.detail}` : "");
      const at = document.createElement("span");
      at.className = "at";
      at.textContent = "t" + message.term + " " + clock(message.at);
      item.append(kind, detail, at);
      el.log.append(item);
    }

    el.footer.textContent = cluster.split_brain
      ? "warning: two nodes claim leadership — inspect the partition"
      : cluster.single_node
        ? "single-node mode · start docker compose to demonstrate failover"
        : `cluster converged · ${nodes.filter((n) => n.reachable).length}/${nodes.length} nodes reachable · polling every ${POLL_MS / 1000}s`;
  }

  function renderStorage(storage) {
    el.storageDot.className = "dot " + (storage.connected ? "live" : "bad");
    el.storageText.textContent = storage.connected
      ? `${storage.bucket} ready`
      : `${storage.bucket || "bucket"} unavailable`;
    el.storageChip.title = storage.connected
      ? `Storage reachable via ${storage.endpoint}; credentials: ${storage.credential_source}`
      : `Storage reason: ${storage.reason}`;
  }

  async function loadState() {
    try {
      const response = await fetch("/api/state", { headers: { Accept: "application/json" } });
      if (!response.ok) throw new Error("HTTP " + response.status);
      const state = await response.json();
      renderCluster(state.cluster);
      renderStorage(state.storage);
      el.clock.textContent = "checked " + new Date(state.at * 1000).toLocaleTimeString([], { hour12: false });
    } catch (error) {
      el.footer.textContent = "console lost contact with this node: " + error.message;
      el.storageDot.className = "dot bad";
      el.storageText.textContent = "state unavailable";
    }
  }

  /* ---------- bucket listing ---------- */

  async function loadObjects() {
    el.objects.replaceChildren();
    const loading = document.createElement("tr");
    const cell = document.createElement("td");
    cell.colSpan = 4;
    cell.className = "empty";
    cell.textContent = "Reading bucket…";
    loading.append(cell);
    el.objects.append(loading);

    try {
      const response = await fetch("/api/objects");
      const body = await response.json();
      if (!response.ok || !body.ok) {
        throw new Error(body.reason ? `storage ${body.reason}` : "HTTP " + response.status);
      }

      el.objects.replaceChildren();
      if (!body.objects.length) {
        const row = document.createElement("tr");
        const empty = document.createElement("td");
        empty.colSpan = 4;
        empty.className = "empty";
        empty.textContent = "No objects under this prefix yet. Upload one above.";
        row.append(empty);
        el.objects.append(row);
        return;
      }

      for (const object of body.objects) {
        const row = document.createElement("tr");
        const key = document.createElement("td");
        key.className = "key";
        key.textContent = object.key;
        const size = document.createElement("td");
        size.className = "num";
        size.textContent = bytes(object.size_bytes);
        const when = document.createElement("td");
        when.className = "when";
        when.textContent = object.last_modified ? new Date(object.last_modified).toLocaleString() : "—";
        const link = document.createElement("td");
        if (object.download_url) {
          const anchor = document.createElement("a");
          anchor.href = object.download_url;
          anchor.target = "_blank";
          anchor.rel = "noopener";
          anchor.textContent = "open";
          link.append(anchor);
        } else {
          link.textContent = "—";
        }
        row.append(key, size, when, link);
        el.objects.append(row);
      }
    } catch (error) {
      el.objects.replaceChildren();
      const row = document.createElement("tr");
      const cell = document.createElement("td");
      cell.colSpan = 4;
      cell.className = "empty";
      cell.textContent = "Bucket listing unavailable: " + error.message;
      row.append(cell);
      el.objects.append(row);
    }
  }

  /* ---------- upload ---------- */

  function showProof(body) {
    el.proof.hidden = false;
    $("p-key").textContent = body.object_key;
    $("p-bucket").textContent = body.bucket;
    $("p-size").textContent = bytes(body.size_bytes) + ` (${body.size_bytes} bytes)`;
    $("p-etag").textContent = body.etag || "—";
    $("p-node").textContent = body.node;
    $("p-verified").textContent = body.verification || "verified";

    if (body.download_url) {
      el.download.hidden = false;
      el.download.href = body.download_url;
      el.note.hidden = false;
      el.note.textContent = `Presigned link expires in ${Math.round(
        (body.download_url_expires_seconds || 900) / 60
      )} minutes. The bucket itself stays private.`;
    } else {
      el.download.hidden = true;
      el.note.hidden = false;
      el.note.textContent = body.warning || "Stored and verified; the download link is not available yet.";
    }
  }

  function clientValidation(file) {
    const name = (file.name || "").toLowerCase();
    const dot = name.lastIndexOf(".");
    const extension = dot >= 0 ? name.slice(dot) : "";
    const allowed = cfg.allowedExtensions || [];
    if (!file.size) return "That file is empty (0 bytes), so there is nothing to store.";
    if (file.size > (cfg.maxUploadMb || 25) * 1024 * 1024) {
      return `That file is larger than the ${cfg.maxUploadMb} MB limit.`;
    }
    if (allowed.length && !allowed.includes(extension)) {
      return `“${extension || name}” is not an allowed type. Allowed: ${allowed.join(" ")}`;
    }
    return null;
  }

  function upload(file) {
    const problem = clientValidation(file);
    if (problem) {
      setResult(problem, "err");
      return;
    }

    const data = new FormData();
    data.append("file", file, file.name);

    el.progress.hidden = false;
    el.progressBar.style.width = "0%";
    el.proof.hidden = true;
    el.download.hidden = true;
    el.note.hidden = true;
    setResult(`Uploading ${file.name} (${bytes(file.size)}) → S3…`);

    const request = new XMLHttpRequest();
    request.open("POST", "/upload");
    request.responseType = "json";
    request.setRequestHeader("Accept", "application/json");

    request.upload.addEventListener("progress", (event) => {
      if (event.lengthComputable) {
        el.progressBar.style.width = Math.round((event.loaded / event.total) * 100) + "%";
      }
    });

    request.addEventListener("load", () => {
      el.progress.hidden = true;
      const body = request.response || {};

      if (request.status === 200 && body.verified_in_s3) {
        setResult(`Stored and verified in ${body.bucket} by ${body.node} · HTTP 200`, "ok");
        showProof(body);
        loadObjects();
        loadState();
        return;
      }

      if (request.status === 413) {
        setResult("Rejected (413): the file exceeds the server's size limit.", "err");
      } else if (request.status === 415) {
        setResult(`Rejected (415): ${body.detail || "file type not allowed"}`, "err");
      } else if (request.status === 400) {
        setResult(`Rejected (400): ${body.detail || "invalid upload"}`, "err");
      } else if (request.status === 503) {
        setResult(`Storage unavailable (503 · ${body.reason || "unknown"}): ${body.detail || ""}`, "err");
      } else {
        setResult(`Upload failed (${request.status}): ${body.detail || body.error || "unexpected response"}`, "err");
      }
    });

    request.addEventListener("error", () => {
      el.progress.hidden = true;
      setResult("Network error: this node did not answer. Check the container.", "err");
    });

    request.send(data);
  }

  el.form.addEventListener("click", () => el.input.click());
  el.input.addEventListener("change", () => {
    if (el.input.files.length) upload(el.input.files[0]);
    el.input.value = "";
  });

  el.form.addEventListener("keydown", (event) => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      el.input.click();
    }
  });

  for (const type of ["dragenter", "dragover"]) {
    el.form.addEventListener(type, (event) => {
      event.preventDefault();
      el.form.classList.add("is-over");
    });
  }
  for (const type of ["dragleave", "drop"]) {
    el.form.addEventListener(type, (event) => {
      event.preventDefault();
      el.form.classList.remove("is-over");
    });
  }
  el.form.addEventListener("drop", (event) => {
    const file = event.dataTransfer && event.dataTransfer.files[0];
    if (file) upload(file);
  });

  /* ---------- manual election ---------- */

  $("election-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = $("election-btn");
    button.disabled = true;
    setResult("Starting a Bully election…");
    try {
      const response = await fetch("/election/start", {
        method: "POST",
        headers: { Accept: "application/json" },
      });
      const body = await response.json();
      if (body.error) {
        setResult("Election endpoint: " + (body.detail || body.error), "warn");
      } else {
        setResult(`Term ${body.term}: coordinator is ${body.leader_id} (${body.status}).`, "ok");
      }
      loadState();
    } catch (error) {
      setResult("Election request failed: " + error.message, "err");
    } finally {
      button.disabled = false;
    }
  });

  $("refresh-objects").addEventListener("click", loadObjects);
  $("env-chip").textContent = cfg.nodeId ? `node ${cfg.priority}` : "";

  if (cfg.singleNode) {
    el.footer.textContent = "single-node mode · docker compose starts the second container";
  }

  loadState();
  loadObjects();
  setInterval(() => {
    if (!document.hidden) loadState();
  }, POLL_MS);
})();