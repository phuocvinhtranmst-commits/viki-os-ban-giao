/* chat-upload.js - POST /upload with automatic unlimited chunked streaming (>16 MB -> 8 MB raw chunks).
   Shared by Main Chat, Partners Chat, Teams Chat, and Brain Files. */
(function () {
  "use strict";

  var STALL_MS = 120000;                // 120s without byte movement cuts a stalled socket
  var SERVER_WAIT_MS = 600000;          // 10 min wait for server finalize on huge media
  var RETRIES = 2;                      // single-request retries
  var CHUNK_THRESHOLD = 16 * 1024 * 1024;
  var CHUNK_SIZE = 8 * 1024 * 1024;
  var CHUNK_RETRIES = 3;

  function makeClock(opt) {
    return (opt && opt.clock) || {
      now: function () { return Date.now(); },
      setInterval: function (fn, ms) { return setInterval(fn, ms); },
      clearInterval: function (id) { clearInterval(id); }
    };
  }

  function failErr(kind, detail) {
    var e = new Error(kind);
    e.kind = kind;
    if (detail) e.detail = detail;
    return e;
  }

  function sendSingle(body, onProgress, opt) {
    opt = opt || {};
    var XHR = opt.XHR || XMLHttpRequest;
    var clock = makeClock(opt);
    var stallMs = opt.stallMs || STALL_MS, waitMs = opt.waitMs || SERVER_WAIT_MS;
    return new Promise(function (resolve, reject) {
      var xhr = new XHR();
      var mark = clock.now(), sent = false, done = false, why = null;
      var cut = function (kind) { if (done) return; why = kind; try { xhr.abort(); } catch (e) {} };
      var watch = clock.setInterval(function () {
        var idle = clock.now() - mark;
        if (!sent && idle > stallMs) cut("stall");
        else if (sent && idle > waitMs) cut("server");
      }, 2000);
      var finish = function (fn, v) { if (done) return; done = true; clock.clearInterval(watch); fn(v); };
      xhr.upload.onprogress = function (e) {
        mark = clock.now();
        if (onProgress && e.lengthComputable) onProgress(e.loaded, e.total);
      };
      xhr.upload.onload = function () { sent = true; mark = clock.now(); if (onProgress && !opt.noSaveSignal) onProgress(-1, -1); };
      xhr.onload = function () { finish(resolve, { status: xhr.status, text: xhr.responseText }); };
      xhr.onerror = function () { finish(reject, failErr("net")); };
      xhr.onabort = function () { finish(reject, failErr(why || "net")); };
      try {
        xhr.open("POST", opt.url || "/upload");
        if (opt.headers) {
          Object.keys(opt.headers).forEach(function (k) { xhr.setRequestHeader(k, opt.headers[k]); });
        }
        xhr.send(body);
      } catch (e) {
        finish(reject, failErr("client", (e && e.message) || String(e)));
      }
    });
  }

  function postJson(url, obj, opt) {
    return sendSingle(JSON.stringify(obj || {}), null, {
      XHR: opt && opt.XHR,
      clock: opt && opt.clock,
      stallMs: (opt && opt.stallMs) || STALL_MS,
      waitMs: (opt && opt.waitMs) || SERVER_WAIT_MS,
      url: url,
      noSaveSignal: true,
      headers: { "Content-Type": "application/json" }
    });
  }

  function sendFile(file, extraFields, onProgress, opt) {
    opt = opt || {};
    extraFields = extraFields || {};
    if (!file || typeof file.size !== "number") {
      return Promise.reject(failErr("client", "invalid file"));
    }
    var thresh = opt.chunkThreshold != null ? opt.chunkThreshold : CHUNK_THRESHOLD;
    var isFilesDest = opt.url === "/files/upload" || extraFields.dest === "files";
    if (file.size <= thresh && !opt.forceChunk) {
      var fd = new FormData();
      fd.append("file", file, opt.filename || file.name || "upload.bin");
      Object.keys(extraFields).forEach(function (k) {
        if (extraFields[k] != null) fd.append(k, extraFields[k]);
      });
      return sendSingle(fd, onProgress, opt);
    }

    var fname = opt.filename || file.name || "upload.bin";
    var brain = extraFields.brain || "";
    var startUrl = opt.startUrl || "/upload/chunked/start";
    var partBase = opt.partUrl || "/upload/chunked/part";
    var finishUrl = opt.finishUrl || (isFilesDest ? "/files/upload/chunked/finish" : "/upload/chunked/finish");

    return postJson(startUrl, { filename: fname, size: file.size, brain: brain }, opt).then(function (sr) {
      var sj = {};
      try { sj = JSON.parse(sr.text) || {}; } catch (e) { sj = {}; }
      if (sr.status !== 200 || !sj.ok || !sj.upload_id) {
        return { status: sr.status || 500, text: sr.text || JSON.stringify({ ok: false, error: sj.error || "start_failed" }) };
      }
      var uid = sj.upload_id;
      var csize = opt.chunkSize || sj.chunk_size || CHUNK_SIZE;
      var offset = 0;

      function nextChunk() {
        if (offset >= file.size) {
          if (onProgress) onProgress(-1, -1);
          var finBody = {
            upload_id: uid,
            brain: brain,
            dest: isFilesDest ? "files" : "",
            path: extraFields.path || "",
            folder: extraFields.folder || ""
          };
          return postJson(finishUrl, finBody, opt);
        }
        var end = Math.min(file.size, offset + csize);
        var blob = file.slice(offset, end);
        var tries = 0;

        function tryPart() {
          var purl = partBase + "?upload_id=" + encodeURIComponent(uid) + "&offset=" + offset;
          return sendSingle(blob, function (loaded) {
            if (onProgress) onProgress(Math.min(file.size, offset + loaded), file.size);
          }, {
            XHR: opt.XHR,
            clock: opt.clock,
            stallMs: opt.stallMs || STALL_MS,
            waitMs: opt.waitMs || SERVER_WAIT_MS,
            url: purl,
            noSaveSignal: true,
            headers: { "Content-Type": "application/octet-stream" }
          }).then(function (pr) {
            var pj = {};
            try { pj = JSON.parse(pr.text) || {}; } catch (e) { pj = {}; }
            if (pr.status === 200 && pj.ok) {
              offset = typeof pj.received === "number" ? pj.received : end;
              if (onProgress) onProgress(offset, file.size);
              return nextChunk();
            }
            if (pr.status === 409 && typeof pj.received === "number" && tries < CHUNK_RETRIES) {
              tries++;
              offset = pj.received;
              return nextChunk();
            }
            if ((pr.status >= 500 || pr.status === 499 || pr.status === 0) && tries < CHUNK_RETRIES) {
              tries++;
              return new Promise(function (r) { setTimeout(r, 1200 * tries); }).then(tryPart);
            }
            return pr;
          }, function (err) {
            var k = (err && err.kind) || "net";
            if ((k === "stall" || k === "net") && tries < CHUNK_RETRIES) {
              tries++;
              return new Promise(function (r) { setTimeout(r, 1200 * tries); }).then(tryPart);
            }
            throw err;
          });
        }
        return tryPart();
      }

      return nextChunk();
    });
  }

  function send(fd, onProgress, opt) {
    opt = opt || {};
    if (!opt.noChunk && fd && typeof fd.get === "function") {
      var f = fd.get("file");
      var thresh = opt.chunkThreshold != null ? opt.chunkThreshold : CHUNK_THRESHOLD;
      if (f && typeof f.slice === "function" && typeof f.size === "number" && (f.size > thresh || opt.forceChunk)) {
        var extra = {};
        if (typeof fd.forEach === "function") {
          fd.forEach(function (v, k) { if (k !== "file" && typeof v === "string") extra[k] = v; });
        }
        return sendFile(f, extra, onProgress, {
          XHR: opt.XHR,
          clock: opt.clock,
          stallMs: opt.stallMs,
          waitMs: opt.waitMs,
          url: opt.url,
          filename: f.name,
          forceChunk: opt.forceChunk,
          chunkSize: opt.chunkSize,
          chunkThreshold: thresh
        });
      }
    }
    return sendSingle(fd, onProgress, opt);
  }

  var API = {
    send: send,
    sendFile: sendFile,
    STALL_MS: STALL_MS,
    SERVER_WAIT_MS: SERVER_WAIT_MS,
    RETRIES: RETRIES,
    CHUNK_THRESHOLD: CHUNK_THRESHOLD,
    CHUNK_SIZE: CHUNK_SIZE,
    CHUNK_RETRIES: CHUNK_RETRIES
  };
  if (typeof window !== "undefined") window.JavisUpload = API;
  if (typeof module !== "undefined" && module.exports) module.exports = API;
})();
