/* Demo User Guide interactive spotlight canvas & 3-slide high-stakes carousel. */
(function () {
  'use strict';

  var dataNode = document.getElementById('guide-interactive-data');
  if (!dataNode) return;

  var DATA;
  try {
    DATA = JSON.parse(dataNode.textContent);
  } catch (error) {
    return;
  }

  function createEl(tag, className, textContent) {
    var el = document.createElement(tag);
    if (className) el.className = className;
    if (textContent !== undefined) el.textContent = textContent;
    return el;
  }

  // ---------- 1. Inside the Clinician Canvas (3-Zone Spotlight) ----------
  var showcase = document.getElementById('canvas-showcase');
  var zoneTriggers = Array.prototype.slice.call(document.querySelectorAll('[data-zone]'));
  var spotlight = document.getElementById('canvas-spotlight');
  var clearBtn = document.getElementById('canvas-clear-focus');
  var zoneDetail = document.getElementById('zone-detail');
  var zoneBadge = document.getElementById('zone-badge');
  var zoneTitle = document.getElementById('zone-title');
  var zoneSummary = document.getElementById('zone-summary');
  var zonePoints = document.getElementById('zone-points');
  var composerHint = document.getElementById('composer-hint-pills');

  var activeZone = 'drawer';

  function selectZone(zoneKey) {
    var cfg = DATA.zones && DATA.zones[zoneKey];
    if (!cfg || !showcase || !spotlight || !zoneDetail) return;
    activeZone = zoneKey;

    showcase.setAttribute('data-active-zone', zoneKey);

    spotlight.classList.remove('is-clear');
    spotlight.style.left = cfg.box.left;
    spotlight.style.top = cfg.box.top;
    spotlight.style.width = cfg.box.width;
    spotlight.style.height = cfg.box.height;
    spotlight.style.borderRadius = cfg.box.radius;

    if (clearBtn) {
      clearBtn.textContent = 'Show full canvas';
      clearBtn.setAttribute('aria-pressed', 'false');
    }

    zoneDetail.classList.add('is-swapping');
    if (zoneBadge) zoneBadge.textContent = cfg.badge;
    if (zoneTitle) zoneTitle.textContent = cfg.title;
    if (zoneSummary) zoneSummary.textContent = cfg.summary;

    if (zonePoints) {
      zonePoints.textContent = '';
      (cfg.points || []).forEach(function (pt) {
        zonePoints.appendChild(createEl('li', '', pt));
      });
    }

    if (composerHint) {
      composerHint.hidden = zoneKey !== 'composer';
    }

    zoneTriggers.forEach(function (el) {
      el.setAttribute('aria-pressed', el.getAttribute('data-zone') === zoneKey ? 'true' : 'false');
    });

    window.requestAnimationFrame(function () {
      zoneDetail.classList.remove('is-swapping');
    });
  }

  if (clearBtn && spotlight) {
    clearBtn.addEventListener('click', function () {
      var masked = !spotlight.classList.contains('is-clear');
      if (masked) {
        spotlight.classList.add('is-clear');
        clearBtn.textContent = 'Refocus active zone';
        clearBtn.setAttribute('aria-pressed', 'true');
      } else {
        selectZone(activeZone);
      }
    });
  }

  zoneTriggers.forEach(function (el) {
    el.addEventListener('click', function () {
      selectZone(el.getAttribute('data-zone'));
    });
  });

  // ---------- 2. Evaluating High-Stakes Clinical Outputs (3-Slide Carousel) ----------
  var carouselShowcase = document.getElementById('carousel-showcase');
  var slidePills = Array.prototype.slice.call(document.querySelectorAll('[data-slide]'));
  var carouselImg = document.getElementById('carousel-image');
  var carouselCaption = document.getElementById('carousel-caption');
  var slideBadge = document.getElementById('slide-badge');
  var slideTitle = document.getElementById('slide-title');
  var slideSummary = document.getElementById('slide-summary');
  var slidePoints = document.getElementById('slide-points');

  var slideOrder = DATA.slideOrder || ['risk', 'dual_rag', 'labs'];

  function selectSlide(slideKey) {
    var cfg = DATA.slides && DATA.slides[slideKey];
    if (slideOrder.indexOf(slideKey) === -1 || !cfg || !carouselShowcase || !carouselImg || !carouselCaption) return;

    carouselShowcase.setAttribute('data-active-slide', slideKey);

    carouselImg.classList.add('is-swapping');
    carouselCaption.classList.add('is-swapping');

    carouselImg.src = cfg.imageSrc;
    carouselImg.alt = cfg.imageAlt;

    if (slideBadge) slideBadge.textContent = cfg.badge;
    if (slideTitle) slideTitle.textContent = cfg.title;
    if (slideSummary) slideSummary.textContent = cfg.summary;

    if (slidePoints) {
      slidePoints.textContent = '';
      (cfg.points || []).forEach(function (pt) {
        slidePoints.appendChild(createEl('li', '', pt));
      });
    }

    slidePills.forEach(function (pill) {
      pill.setAttribute('aria-selected', pill.getAttribute('data-slide') === slideKey ? 'true' : 'false');
    });

    window.requestAnimationFrame(function () {
      carouselImg.classList.remove('is-swapping');
      carouselCaption.classList.remove('is-swapping');
    });
  }

  slidePills.forEach(function (pill) {
    pill.addEventListener('click', function () {
      selectSlide(pill.getAttribute('data-slide'));
    });
  });

  selectZone('drawer');
  selectSlide(slideOrder[0]);
})();
