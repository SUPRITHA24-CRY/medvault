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
    toast.innerHTML = '<i data-lucide="' + (icons[type] || 'info') + '"></i><span>' + msg + '</span><button class="toast-close" onclick="this.parentElement.remove()"><i data-lucide="x"></i></button>';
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
    }, { threshold: 0.1 });
    document.querySelectorAll('.card, .table-container').forEach(function (el) {
      el.classList.add('scroll-reveal');
      observer.observe(el);
    });
  }

  /* ── Init ────────────────────────────────────────── */
  document.addEventListener('DOMContentLoaded', function () {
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
