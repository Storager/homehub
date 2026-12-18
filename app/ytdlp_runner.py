"""Run yt-dlp with fragment files in a separate temporary directory."""
import os
import sys


def install_fragment_patch():
    from yt_dlp.downloader.fragment import FragmentFD

    original = FragmentFD._download_fragment
    if getattr(original, '_homehub_fragment_dir', False):
        return

    def _download_fragment(self, ctx, *args, **kwargs):
        root = os.environ.get('HOMEHUB_YTDLP_FRAGMENT_DIR')
        tmpfilename = ctx.get('tmpfilename')
        if not root or not os.path.isdir(root) or not tmpfilename or tmpfilename == '-':
            return original(self, ctx, *args, **kwargs)
        saved = tmpfilename
        ctx['tmpfilename'] = os.path.join(root, os.path.basename(saved))
        try:
            return original(self, ctx, *args, **kwargs)
        finally:
            ctx['tmpfilename'] = saved

    _download_fragment._homehub_fragment_dir = True
    FragmentFD._download_fragment = _download_fragment


def main():
    install_fragment_patch()
    from yt_dlp import main as yt_dlp_main
    return yt_dlp_main()


if __name__ == '__main__':
    sys.exit(main())
