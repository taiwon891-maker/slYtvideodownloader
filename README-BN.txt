PRO VIDEO DOWNLOADER - TERMUX SETUP

1) ZIP extract করুন।
2) Termux-এ:
   pkg update -y && pkg upgrade -y
   pkg install python ffmpeg unzip -y
   termux-setup-storage
3) Extract করা ফোল্ডারে যান:
   cd ~/Pro-Video-Downloader
4) Install:
   pip install -r requirements.txt
5) Run:
   python app.py
6) Browser:
   http://127.0.0.1:5000

নোট:
- FFmpeg লাগবে MP3 conversion এবং video/audio merge-এর জন্য।
- 1080p/4K সব ভিডিওতে নাও থাকতে পারে।
- শুধু আপনার নিজের বা ডাউনলোডের অনুমতি থাকা কনটেন্ট ব্যবহার করুন।
- YouTube-এর নিয়ম ও কপিরাইট মেনে চলুন।
- এটি লোকাল ডিভাইসের জন্য; public internet-এ প্রকাশ করার আগে authentication ও security যোগ করুন।
