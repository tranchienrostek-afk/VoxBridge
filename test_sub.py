import asyncio, uuid, os
from app.downloader import download_subtitles_only
from app.dub_helpers import find_subtitle_file, parse_subtitle_file

async def main():
    job_dir = f'test_job3_{uuid.uuid4().hex[:8]}'
    os.makedirs(job_dir)
    sub = await download_subtitles_only('https://www.youtube.com/watch?v=6bs5b4FltCU', job_dir)
    print('Found sub:', sub)
    if sub:
        print(parse_subtitle_file(sub)[:3])

if __name__ == "__main__":
    asyncio.run(main())
