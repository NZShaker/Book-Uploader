# Book Upload Helper

Gets your audiobooks and ebooks ready to share. It checks each book, warns you about anything odd, writes the description, gets the cover and makes the .torrent file.

It runs on your own computer and opens as a page in your browser.

## What it does

- Checks a whole folder of books in one go
- Sorts them into **Ready** (green), **Please check** (orange, and it tells you why) and **Can't be used** (red)
- Looks for the right title, author, reader, series number and cover
- Checks if a site already has the book, if that site can be searched
- Checks your books against the site's rules for quality and file types
- Uploads one book at a time, if the site has an upload part, and only after you say yes
- Adds the finished upload to qBittorrent so it starts seeding
- Tells you when there's a newer version here

It never renames, changes or deletes your books. It only moves one if you ask it to tidy up.

## Getting it

Click the green **Code** button at the top of this page, then **Download ZIP**, and unpack it.

## Starting it

**Windows**

1. Install [Python](https://www.python.org/downloads/) and tick **Add Python to PATH** during the install.
2. Open the Start menu, type `cmd`, press Enter, then type this and press Enter:
   ```
   py -m pip install mutagen pymediainfo
   ```
3. Double-click **Start Book Upload Helper.bat**.

**Linux**

Right-click **Start Book Upload Helper on Linux.sh** and choose **Run as a Program**. If you don't have that choice, open a terminal in the folder and type:
```
sh "Start Book Upload Helper on Linux.sh"
```
It needs Python 3.10 or newer.

Mac and seedbox steps are in [Read Me.txt](Read%20Me.txt).

## Your first check

1. Click **Choose folder** and pick the folder your books are in.
2. Click **Check books** and wait.
3. Look at the orange ones and follow what they say.
4. Click **Make files**. Everything it makes goes in the **Finished** folder.

## Adding your site

No sites are included, so you add your own.

1. Look at your site's rules first and make sure tools like this one are allowed.
2. Click **Sites** and open **Add your own site**.
3. Type its name and address, add your API key if the site gives you one, and paste in its upload rules.

An **Upload** button needs a small site file made for that site. If you can code, `Sites/Example site.txt` shows how to make one. Without one, the helper still checks your books and makes the files, and you upload by hand.

## Keep your keys private

Your keys and addresses stay on your own computer. Never share these, or put them on GitHub:

- the `Sites` folder once you've added a site
- `Private Settings.json`
- `Checked Books.json`
- `Uploaded.json`

## Good to know

- "Ready" means nothing looked wrong. The site's staff still have the last word.
- It can't hear who is reading. If your file doesn't say, play the first minute yourself.
- The full instructions are in [Read Me.txt](Read%20Me.txt).

Made with the help of AI.
