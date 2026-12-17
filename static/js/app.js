(function () {
  /* ── Lucide Icons ─────────────────────────────────── */
  function initLucide() {
    if (typeof lucide !== 'undefined') lucide.createIcons();
  }

  /* ── Toast Notification System ───────────────────── */
  window.showToast = function (msg, type) {
    type = type || 'info';
    var container = document.getElementById('toast-container');
    if (!container) {
      container = document.createElement('div');
      container.id = 'toast-container';
      document.body.appendChild(container);
    }
    var icons = { success: 'check-circle-2', error: 'x-circle', info: 'info', warning: 'alert-triangle' };
    var toast = document.createElement('div');
    toast.className = 'toast toast-' + type;
    var icon = document.createElement('i');
    icon.setAttribute('data-lucide', icons[type] || 'info');
    var message = document.createElement('span');
    message.textContent = String(msg);
    var close = document.createElement('button');
    close.className = 'toast-close';
    close.type = 'button';
    close.setAttribute('aria-label', 'Dismiss notification');
    close.innerHTML = '<i data-lucide="x"></i>';
    close.addEventListener('click', function () { toast.remove(); });
    toast.appendChild(icon);
    toast.appendChild(message);
    toast.appendChild(close);
    container.appendChild(toast);
    if (typeof lucide !== 'undefined') lucide.createIcons();
    requestAnimationFrame(function () {
      requestAnimationFrame(function () { toast.classList.add('show'); });
    });
    setTimeout(function () {
      toast.classList.remove('show');
      setTimeout(function () { toast.remove(); }, 400);
    }, 4500);
  };

  /* ── Auto-dismiss Flask Alerts ─────────────────── */
  function initAlerts() {
    document.querySelectorAll('.alert').forEach(function (el) {
      setTimeout(function () {
        el.style.transition = 'all 0.4s ease';
        el.style.opacity = '0';
        el.style.transform = 'translateX(30px)';
        setTimeout(function () { el.remove(); }, 400);
      }, 5000);
    });
  }

  /* ── Stagger Animations ────────────────────────── */
  function initStagger() {
    document.querySelectorAll('.stagger-in').forEach(function (el, i) {
      el.style.animationDelay = (i * 0.07) + 's';
    });
  }

  /* ── Bar Chart Animations ──────────────────────── */
  function initBarCharts() {
    document.querySelectorAll('.bar-fill[data-width]').forEach(function (bar) {
      var w = bar.getAttribute('data-width');
      setTimeout(function () {
        requestAnimationFrame(function () { bar.style.width = w; });
      }, 400);
    });
  }

  /* ── Number Counter Animation ──────────────────── */
  function animateCounters() {
    document.querySelectorAll('.stat-num').forEach(function (el) {
      var rawText = el.textContent.trim();
      var prefix = '';
      var suffix = '';
      var num;
      // Handle ₹ prefix and similar
      if (rawText.startsWith('₹')) {
        prefix = '₹';
        num = parseFloat(rawText.slice(1).replace(/,/g, ''));
      } else {
        num = parseFloat(rawText.replace(/,/g, ''));
      }
      if (isNaN(num) || num === 0) return;
      var start = 0;
      var duration = 1200;
      var startTime = null;
      function step(ts) {
        if (!startTime) startTime = ts;
        var progress = Math.min((ts - startTime) / duration, 1);
        var eased = 1 - Math.pow(1 - progress, 3);
        var current = Math.round(eased * num);
        el.textContent = prefix + current.toLocaleString('en-IN') + suffix;
        if (progress < 1) requestAnimationFrame(step);
      }
      requestAnimationFrame(step);
    });
  }

  /* ── Ripple Effect on Buttons ──────────────────── */
  function initRipple() {
    document.querySelectorAll('.btn').forEach(function (btn) {
      btn.addEventListener('click', function (e) {
        var rect = btn.getBoundingClientRect();
        var size = Math.max(rect.width, rect.height) * 2;
        var x = e.clientX - rect.left - size / 2;
        var y = e.clientY - rect.top - size / 2;
        var ripple = document.createElement('span');
        ripple.className = 'ripple-circle';
        ripple.style.cssText = 'width:' + size + 'px;height:' + size + 'px;left:' + x + 'px;top:' + y + 'px;';
        btn.appendChild(ripple);
        setTimeout(function () { ripple.remove(); }, 700);
      });
    });
  }

  /* ── Live Clock ────────────────────────────────── */
  function initClock() {
    var clockEl = document.getElementById('live-clock');
    if (!clockEl) return;
    function tick() {
      var now = new Date();
      var h = now.getHours(), m = now.getMinutes(), s = now.getSeconds();
      var ampm = h >= 12 ? 'PM' : 'AM';
      h = h % 12 || 12;
      clockEl.textContent =
        String(h).padStart(2, '0') + ':' +
        String(m).padStart(2, '0') + ':' +
        String(s).padStart(2, '0') + ' ' + ampm;
    }
    tick();
    setInterval(tick, 1000);
  }

  /* ── Page Loader ───────────────────────────────── */
  function initPageLoader() {
    var loader = document.getElementById('page-loader');
    if (!loader) return;
    window.addEventListener('load', function () {
      loader.classList.add('done');
      setTimeout(function () { loader.remove(); }, 600);
    });
  }

  /* ── Smooth Table Row Hover Enhancement ─────────── */
  function initTableRowHighlight() {
    document.querySelectorAll('.modern-table tbody tr').forEach(function (row, i) {
      row.style.animationDelay = (i * 0.04) + 's';
      row.classList.add('row-fade-in');
    });
  }

  /* ── Sidebar Active State Enhancement ───────────── */
  function initSidebarActive() {
    var path = window.location.pathname;
    document.querySelectorAll('.sidebar-menu .menu-item a').forEach(function (link) {
      var href = link.getAttribute('href');
      if (href && path === href) {
        link.classList.add('active');
      }
    });
  }

  /* ── Card Tilt Effect on hover ───────────────────── */
  function initCardTilt() {
    document.querySelectorAll('.stat-card').forEach(function (card) {
      card.addEventListener('mousemove', function (e) {
        var rect = card.getBoundingClientRect();
        var x = (e.clientX - rect.left) / rect.width - 0.5;
        var y = (e.clientY - rect.top) / rect.height - 0.5;
        card.style.transform = 'translateY(-6px) rotateX(' + (-y * 8) + 'deg) rotateY(' + (x * 8) + 'deg) scale(1.01)';
      });
      card.addEventListener('mouseleave', function () {
        card.style.transform = '';
        card.style.transition = 'transform 0.5s cubic-bezier(0.34, 1.56, 0.64, 1)';
      });
    });
  }

  /* ── Sidebar Toggle ─────────────────────────────── */
  window.toggleSidebar = function () {
    var sidebar = document.getElementById('appSidebar');
    var overlay = document.getElementById('sidebarOverlay');
    if (!sidebar) return;
    sidebar.classList.toggle('active');
    if (overlay) overlay.classList.toggle('active');
    document.body.classList.toggle('sidebar-open');
  };

  document.addEventListener('click', function (event) {
    var sidebar = document.getElementById('appSidebar');
    var toggleBtn = document.querySelector('.mobile-menu-btn');
    if (
      window.innerWidth <= 1100 &&
      sidebar &&
      sidebar.classList.contains('active') &&
      !sidebar.contains(event.target) &&
      toggleBtn &&
      !toggleBtn.contains(event.target)
    ) {
      sidebar.classList.remove('active');
      var overlay = document.getElementById('sidebarOverlay');
      if (overlay) overlay.classList.remove('active');
      document.body.classList.remove('sidebar-open');
    }
  });

  /* ── Safe Markdown-lite Formatter for AI Replies ── */
  window.renderAiMarkdown = function (rawText) {
    var escaped = String(rawText || '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;');
    var lines = escaped.split(/\r?\n/);
    var html = [];
    var inList = false;

    function formatInline(str) {
      return str
        .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
        .replace(/\*([^*]+)\*/g, '<em>$1</em>')
        .replace(/`([^`]+)`/g, '<code>$1</code>');
    }

    for (var i = 0; i < lines.length; i++) {
      var line = lines[i].trim();
      if (/^[-•]\s+/.test(line) || /^\d+\.\s+/.test(line)) {
        if (!inList) {
          html.push('<ul>');
          inList = true;
        }
        var item = line.replace(/^([-•]|\d+\.)\s+/, '');
        html.push('<li>' + formatInline(item) + '</li>');
      } else {
        if (inList) {
          html.push('</ul>');
          inList = false;
        }
        if (line === '') {
          html.push('<div style="height:0.45rem;"></div>');
        } else {
          html.push('<p style="margin:0 0 0.25rem;">' + formatInline(line) + '</p>');
        }
      }
    }
    if (inList) html.push('</ul>');
    return html.join('');
  };

  /* ── Password Visibility Toggle ────────────────── */
  window.togglePassword = function (btn) {
    var wrap = btn.closest('.password-wrap');
    if (!wrap) return;
    var input = wrap.querySelector('input');
    if (!input) return;
    var isHidden = input.type === 'password';
    input.type = isHidden ? 'text' : 'password';
    btn.setAttribute('aria-label', isHidden ? 'Hide password' : 'Show password');
    btn.innerHTML = '<i data-lucide="' + (isHidden ? 'eye-off' : 'eye') + '"></i>';
    initLucide();
  };

  /* ── Intersection Observer for scroll animations ─── */
  function initScrollReveal() {
    if (!window.IntersectionObserver) return;
    var observer = new IntersectionObserver(function (entries) {
      entries.forEach(function (entry) {
        if (entry.isIntersecting) {
          entry.target.classList.add('revealed');
          observer.unobserve(entry.target);
        }
      });
    }, { threshold: 0.05 });
    document.querySelectorAll('.card, .table-container').forEach(function (el) {
      el.classList.add('scroll-reveal');
      observer.observe(el);
    });
  }

  /* ── Animated Aurora + Particle Constellation Background ── */
  function initAnimatedBackground() {
    if (document.querySelector('.animated-bg')) return;
    var layer = document.createElement('div');
    layer.className = 'animated-bg';
    layer.setAttribute('aria-hidden', 'true');
    layer.innerHTML =
      '<div class="bg-blob bg-blob-1"></div>' +
      '<div class="bg-blob bg-blob-2"></div>' +
      '<div class="bg-blob bg-blob-3"></div>' +
      '<canvas id="bg-canvas"></canvas>';
    document.body.insertBefore(layer, document.body.firstChild);

    if (window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
      return;
    }

    var canvas = document.getElementById('bg-canvas');
    if (!canvas || !canvas.getContext) return;
    var ctx = canvas.getContext('2d');
    var width = 0, height = 0, dpr = Math.min(window.devicePixelRatio || 1, 2);
    var mouse = { x: -9999, y: -9999 };
    var nodes = [];
    var nodeCount = window.innerWidth < 768 ? 22 : 44;

    var rgb = '99, 102, 241';
    if (document.body.classList.contains('doctor-portal')) rgb = '14, 165, 233';
    else if (document.body.classList.contains('patient-portal')) rgb = '37, 99, 235';
    else if (document.body.classList.contains('auth-portal')) rgb = '13, 148, 136';

    function resize() {
      width = window.innerWidth;
      height = window.innerHeight;
      canvas.width = width * dpr;
      canvas.height = height * dpr;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    }
    resize();
    window.addEventListener('resize', resize);
    window.addEventListener('mousemove', function (e) {
      mouse.x = e.clientX;
      mouse.y = e.clientY;
    }, { passive: true });
    window.addEventListener('mouseleave', function () {
      mouse.x = -9999;
      mouse.y = -9999;
    });

    for (var i = 0; i < nodeCount; i++) {
      nodes.push({
        x: Math.random() * width,
        y: Math.random() * height,
        vx: (Math.random() - 0.5) * 0.45,
        vy: (Math.random() - 0.5) * 0.45,
        r: 1.8 + Math.random() * 2.4,
        plus: i % 7 === 0
      });
    }

    var rafId = null;
    function frame() {
      if (document.hidden) {
        rafId = requestAnimationFrame(frame);
        return;
      }
      ctx.clearRect(0, 0, width, height);

      for (var i = 0; i < nodes.length; i++) {
        var n = nodes[i];
        n.x += n.vx;
        n.y += n.vy;

        if (n.x < -20) n.x = width + 20;
        else if (n.x > width + 20) n.x = -20;
        if (n.y < -20) n.y = height + 20;
        else if (n.y > height + 20) n.y = -20;

        var dxm = mouse.x - n.x;
        var dym = mouse.y - n.y;
        var distM = Math.sqrt(dxm * dxm + dym * dym);
        if (distM < 150 && distM > 1) {
          n.x -= (dxm / distM) * 0.35;
          n.y -= (dym / distM) * 0.35;
        }

        for (var j = i + 1; j < nodes.length; j++) {
          var m = nodes[j];
          var dx = n.x - m.x;
          var dy = n.y - m.y;
          var dist = Math.sqrt(dx * dx + dy * dy);
          if (dist < 145) {
            var alpha = (1 - dist / 145) * 0.18;
            ctx.strokeStyle = 'rgba(' + rgb + ', ' + alpha.toFixed(3) + ')';
            ctx.lineWidth = 1;
            ctx.beginPath();
            ctx.moveTo(n.x, n.y);
            ctx.lineTo(m.x, m.y);
            ctx.stroke();
          }
        }

        ctx.fillStyle = 'rgba(' + rgb + ', 0.34)';
        if (n.plus) {
          ctx.fillRect(n.x - 4, n.y - 1.2, 8, 2.4);
          ctx.fillRect(n.x - 1.2, n.y - 4, 2.4, 8);
        } else {
          ctx.beginPath();
          ctx.arc(n.x, n.y, n.r, 0, Math.PI * 2);
          ctx.fill();
        }
      }
      rafId = requestAnimationFrame(frame);
    }
    rafId = requestAnimationFrame(frame);
  }

  /* ── Init ────────────────────────────────────────── */
  document.addEventListener('DOMContentLoaded', function () {
    initAnimatedBackground();
    initLucide();
    initAlerts();
    initStagger();
    initBarCharts();
    initRipple();
    initClock();
    initPageLoader();
    initTableRowHighlight();
    initSidebarActive();
    initCardTilt();
    initScrollReveal();
    setTimeout(animateCounters, 300);
  });
})();
