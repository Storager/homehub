// Register Service Worker for PWA
(function(){
    if ('serviceWorker' in navigator) {
        window.addEventListener('load', function(){
            const base = window.HOMEHUB_BASE || '';
            navigator.serviceWorker.register(base + '/sw.js', { scope: base + '/' })
                .catch(function(err){ console.warn('SW registration failed', err); });
        });
    }
})();
