/* MyMusic 官网 · 交互脚本（无依赖） */
(function () {
  'use strict';

  // ---- 复制 sha256 ----
  function copyText(t) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      return navigator.clipboard.writeText(t);
    }
    return new Promise(function (ok, fail) {
      var ta = document.createElement('textarea');
      ta.value = t; ta.style.position = 'fixed'; ta.style.opacity = '0';
      document.body.appendChild(ta); ta.select();
      try { document.execCommand('copy') ? ok() : fail(); } catch (e) { fail(); }
      document.body.removeChild(ta);
    });
  }
  document.addEventListener('click', function (e) {
    var b = e.target.closest ? e.target.closest('[data-copy],[data-copy-text]') : null;
    if (!b) return;
    var sel = b.getAttribute('data-copy');
    var el = sel ? document.querySelector(sel) : null;
    var text = (b.getAttribute('data-copy-text') || (el ? el.textContent : '') || '').trim();
    if (!text) return;
    copyText(text).then(function () {
      var t = b.textContent; b.textContent = '已复制 ✓';
      setTimeout(function () { b.textContent = t; }, 1500);
    }, function () { b.textContent = '复制失败'; });
  });

  // ---- 截图灯箱 ----
  var dlg = document.getElementById('lightbox');
  if (dlg && dlg.showModal) {
    document.querySelectorAll('.shot img').forEach(function (img) {
      img.parentElement.addEventListener('click', function (ev) {
        ev.preventDefault();
        dlg.querySelector('img').src = img.src;
        dlg.querySelector('img').alt = img.alt || '';
        dlg.showModal();
      });
    });
    dlg.addEventListener('click', function () { dlg.close(); });
    dlg.addEventListener('cancel', function () { dlg.close(); });
  }


  // ---- 微信二维码弹窗 ----
  (function () {
    var wx = document.createElement('dialog');
    wx.id = 'wxdlg';
    wx.innerHTML = '<div class="wxcard">' +
      '<div class="wxhead"><b>微信扫一扫 · 添加好友</b><button type="button" class="wxclose" aria-label="关闭">×</button></div>' +
      '<img src="assets/wechat-qr.png" alt="微信二维码" width="442" height="443">' +
      '<p class="wxid">微信号 <span class="mono" id="wxidtext">wxid_c4yrhprd8cd821</span> <button type="button" class="copybtn" data-copy-text="wxid_c4yrhprd8cd821">复制</button></p>' +
      '<p class="wxtip">打开微信「扫一扫」，或搜索微信号添加。</p>' +
      '</div>';
    document.body.appendChild(wx);
    wx.addEventListener('click', function (ev) {
      if (ev.target === wx || (ev.target.closest && ev.target.closest('.wxclose'))) wx.close();
    });
    document.querySelectorAll('[data-wx]').forEach(function (btn) {
      btn.addEventListener('click', function (ev) {
        ev.preventDefault();
        if (wx.showModal) wx.showModal(); else wx.setAttribute('open', '');
      });
    });
  })();

  // ---- 滚动出现 ----
  if ('IntersectionObserver' in window) {
    var io = new IntersectionObserver(function (ents) {
      ents.forEach(function (en) { if (en.isIntersecting) { en.target.classList.add('in'); io.unobserve(en.target); } });
    }, { rootMargin: '0px 0px -8% 0px' });
    document.querySelectorAll('.reveal').forEach(function (el) { io.observe(el); });
  } else {
    document.querySelectorAll('.reveal').forEach(function (el) { el.classList.add('in'); });
  }

  // ---- manifest.json：统一填版本/日期/sha（下载页与首页共用） ----
  fetch('manifest.json').then(function (r) { return r.json(); }).then(function (m) {
    document.querySelectorAll('[data-mf]').forEach(function (el) {
      var k = el.getAttribute('data-mf');
      if (m[k] !== undefined && m[k] !== null) el.textContent = m[k];
    });
    if (m.files) {
      document.querySelectorAll('[data-mf-sha]').forEach(function (el) {
        var name = el.getAttribute('data-mf-sha');
        for (var i = 0; i < m.files.length; i++) {
          if (m.files[i].name === name) { el.textContent = m.files[i].sha256 || ''; break; }
        }
      });
    }
  }).catch(function () { /* 离线/直接打开时不致命 */ });

  // ---- 浏览 / 下载计数（2026-12-25）：只做匿名计数，不设 cookie ----
  (function () {
    function hit(e) {
      try {
        var url = '/api/track?e=' + e + '&t=' + Date.now();
        if (navigator.sendBeacon) { navigator.sendBeacon(url); }
        else { (new Image()).src = url; }
      } catch (err) {}
    }
    hit('pv');
    document.addEventListener('click', function (ev) {
      var a = ev.target && ev.target.closest ? ev.target.closest('a') : null;
      if (!a) return;
      var href = a.getAttribute('href') || '';
      if (/\.img\.zst(\?|#|$)/i.test(href)) hit('download');
    }, true);
    fetch('stats.json', { cache: 'no-store' }).then(function (r) { return r.json(); }).then(function (st) {
      var el = document.getElementById('siteStats');
      if (el && st && typeof st.pv === 'number') {
        el.textContent = '浏览 ' + Number(st.pv).toLocaleString() + ' · 下载 ' + Number(st.download || 0).toLocaleString();
      }
    }).catch(function () {});
  })();

  // ---- 页脚年份 ----
  document.querySelectorAll('[data-year]').forEach(function (el) { el.textContent = new Date().getFullYear(); });
})();
