/* Hangi sayfa acik: sayfa cizilmeden once karar verilir (#panel -> panel, aksi halde yuvarlak masa).
   Ayri dosyadir: index.html readfile ile sunuldugu icin satir ici kod calismaz. */
(function () {
    var h = document.documentElement;
    function sec() { h.classList.toggle('masa-acik', location.hash !== '#panel'); }
    sec();
    window.addEventListener('hashchange', sec);
})();
