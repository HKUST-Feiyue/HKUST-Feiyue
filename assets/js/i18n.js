(() => {
  const dictionaryUrl = new URL('../../data/i18n.json', document.currentScript.src);
  const storageKey = 'hkust-feiyue-lang';
  const embedded = document.querySelector('#site-translations');
  const dictionary = embedded ? Promise.resolve(JSON.parse(embedded.textContent)) : fetch(dictionaryUrl).then(response => {
    if (!response.ok) throw new Error('Could not load translations');
    return response.json();
  });
  const ready = dictionary.then(translations => {
    const toggle = document.querySelector('.language-toggle');
    const languages = Object.keys(HKUST_LOCALES);
    let active = languages.find(key => HKUST_LOCALES[key].html === document.documentElement.lang) ?? 'en';
    const language = () => active;
    const nextLanguage = () => languages[(languages.indexOf(active) + 1) % languages.length];
    const t = (key, params = {}) => {
      // Translation keys are the original Simplified Chinese interface copy.
      const dictionary = translations[active] ?? {};
      const value = dictionary[key] ?? key;
      return value.replace(/\{(\w+)\}/g, (_, name) => {
        const value = String(params[name] ?? '');
        return dictionary[value] ?? value;
      });
    };
    const text = (node, key, params = {}) => {
      node.dataset.i18n = key;
      node.dataset.i18nParams = JSON.stringify(params);
      node.textContent = t(key, params);
      return node;
    };
    const attribute = (node, name, key) => {
      node.setAttribute('data-i18n-' + name, key);
      node.setAttribute(name, t(key));
    };
    const apply = (root = document) => {
      root.querySelectorAll('[data-i18n]').forEach(node => {
        node.textContent = t(node.dataset.i18n, JSON.parse(node.dataset.i18nParams || '{}'));
      });
      for (const name of ['aria-label', 'title', 'placeholder', 'content', 'label']) {
        root.querySelectorAll('[data-i18n-' + name + ']').forEach(node => {
          node.setAttribute(name, t(node.getAttribute('data-i18n-' + name)));
        });
      }
      for (const prefix of ['og:', 'twitter:']) {
        document.querySelector(`meta[${prefix === 'og:' ? 'property' : 'name'}="${prefix}title"]`)?.setAttribute('content', document.title);
        document.querySelector(`meta[${prefix === 'og:' ? 'property' : 'name'}="${prefix}description"]`)?.setAttribute('content', document.querySelector('meta[name="description"]').content);
      }
      document.querySelector('meta[property="og:locale"]')?.setAttribute('content', HKUST_LOCALES[active].og);
    };
    const setLanguage = (lang) => {
      active = lang;
      document.documentElement.lang = HKUST_LOCALES[lang].html;
      toggle.setAttribute('aria-label', t('当前语言为{current}，切换到{next}', {
        current: HKUST_LOCALES[lang].name, next: HKUST_LOCALES[nextLanguage()].name
      }));
      try { localStorage.setItem(storageKey, lang); } catch {}
      const url = new URL(location.href);
      url.searchParams.set('lang', lang);
      history.replaceState(history.state, '', url);
      apply();
      const haiLang = lang === 'zh-CN' ? 'zh' : lang === 'zh' ? 'zh-Hant' : 'en';
      document.querySelectorAll('a[data-hai-link]').forEach(link => {
        try {
          const dest = new URL(link.href);
          dest.searchParams.set('lang', haiLang);
          link.href = dest.toString();
        } catch {}
      });
      dispatchEvent(new Event('hkust:language'));
    };
    toggle.addEventListener('click', () => setLanguage(nextLanguage()));
    addEventListener('popstate', () => {
      const requested = new URLSearchParams(location.search).get('lang');
      if (Object.hasOwn(HKUST_LOCALES, requested)) setLanguage(requested);
    });
    addEventListener('storage', event => {
      if (event.key === storageKey && Object.hasOwn(HKUST_LOCALES, event.newValue)) setLanguage(event.newValue);
    });
    setLanguage(language());
    delete document.documentElement.dataset.languagePending;
    return { t, text, attribute, apply, language };
  }).catch(error => {
    document.documentElement.lang = 'en';
    delete document.documentElement.dataset.languagePending;
    throw error;
  });
  window.HKUST_I18N = { ready };
})();
