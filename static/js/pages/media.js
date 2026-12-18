document.getElementById('creator').value = localStorage.getItem('username');
document.querySelectorAll('input[name="user"]').forEach(i=> i.value = localStorage.getItem('username'));
// Hide delete/rename controls for unauthorized users
(function(){
    const adminName = window.HomeHubAdmin.names[0];
    const current = localStorage.getItem('username');
    const allowed = creator => current === creator || current === adminName || current === 'Administrator' || current === 'admin';
    document.querySelectorAll('.delete-form').forEach(f => {
        if (!allowed(f.getAttribute('data-creator'))) f.style.display = 'none';
    });
    document.querySelectorAll('.rename-btn').forEach(b => {
        if (!allowed(b.getAttribute('data-creator'))) b.style.display = 'none';
    });
})();
// Rename a download from the page
document.querySelectorAll('.rename-btn').forEach(btn => {
    btn.addEventListener('click', async function(){
        const form = btn.closest('li').querySelector('.rename-form');
        const current = btn.getAttribute('data-name') || '';
        const name = await promptDialog({
            title: t('Rename download'),
            message: t('Shown on this page and used for the file name.'),
            label: t('Name'),
            value: current,
            confirmText: t('Rename'),
            validate: function(value){
                const v = (value || '').trim();
                if (!v) return t('Name cannot be empty.');
                if (v.length > 256) return t('The name can be at most {num} characters.', { num: 256 });
                return '';
            }
        });
        if (name === null) return;
        form.querySelector('input[name="name"]').value = name.trim();
        form.submit();
    });
});
// Poll media progress
(function(){
    function poll(item){
        const id = item.getAttribute('data-id');
        fetch(window.homehubUrl('/media/status/' + id)).then(r=>r.json()).then(d=>{
            if (d.status === 'pending'){
                const p = item.querySelector('.progress-line');
                const chip = item.querySelector('.status-chip');
                if (p){
                    if (d.progress && /%$/.test(d.progress)){
                        chip.textContent = t('Downloading…');
                        p.textContent = d.progress;
                    } else {
                        chip.textContent = t('Starting…');
                        p.textContent = t('Will take a while…');
                    }
                }
                setTimeout(()=>poll(item), 2500);
            } else if (d.status === 'done' && d.filepath){
                // replace chip with Preview and Download links
                const chip = item.querySelector('.status-chip');
                if (chip){ 
                    chip.outerHTML = `
                        <a href="${window.homehubUrl('/media/preview/' + d.filepath)}" target="_blank" rel="noopener noreferrer" class="btn btn-secondary btn-sm" aria-label="${th('Preview {name} in new tab', { name: d.filepath })}">
                            <i class="fa-solid fa-eye" aria-hidden="true"></i> ${th('Preview')}
                        </a>
                        <a href="${window.homehubUrl('/media/' + d.filepath)}" class="btn btn-secondary btn-sm">
                            <i class="fa-solid fa-download" aria-hidden="true"></i> ${th('Download')}
                        </a>
                    `; 
                }
                const p = item.querySelector('.progress-line');
                if (p) p.textContent = '';
            } else if (d.status === 'unsupported'){
                const chip = item.querySelector('.status-chip');
                if (chip){ chip.textContent = t('Site not supported'); chip.className = 'px-2.5 py-1 rounded-full text-xs font-medium bg-red-100 text-red-800 status-chip'; }
                const p = item.querySelector('.progress-line');
                if (p) p.textContent = t('For a direct file link, open it in your browser and save it from there.');
            } else if (d.status === 'error'){
                const chip = item.querySelector('.status-chip');
                if (chip){ chip.textContent = t('Error'); chip.className = 'px-2.5 py-1 rounded-full text-xs font-medium bg-red-100 text-red-800 status-chip'; }
            }
        }).catch(()=> setTimeout(()=>poll(item), 2000));
    }
    // Start polling for each pending row
    document.querySelectorAll('li[data-id]').forEach(li=>{
        if (li.querySelector('.status-chip')) poll(li);
    });
})();
