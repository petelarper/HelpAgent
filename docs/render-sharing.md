# Remote shell and shared Blender renders

For your own computers. The console's **Render** page writes one command. You paste it into Terminal on your Mac, and the
page shows the progress. The command runs `tools/share_render.py`, which signs in to the other computers with your own SSH
key. The server never starts a render or holds your files, and other computers still can't reach each other.

## Add a computer

1. In the console, choose **Add a computer** and run the command on it.
2. Install the same Blender version as on your Mac.

It must be a Mac: Windows has no `rsync`. For a shell, open **Shell** in the console.

## Render

1. Open **Render** and tick the computers to use.
2. Fill in the project folder, the Blender file and the frames. List other files the scene needs, such as textures.
3. Copy the command and paste it into Terminal on the computer you start from.

The first run copies the files to the other computers. Later runs send only what changed. For a scene made by a script,
choose **Python script**. The car-on-gray film edit, split on its cuts, is:

- Frame ranges: `0:72,72:120,120:156,156:180,180:204,204:264,264:300,300:360`
- Blender arguments: `-b --factory-startup --python-exit-code 1 -P film/edit.py -- "{out}" car "frames={from}:{to}" nobg`
- Other files: `film/*.py assets`

Split on cuts because two kinds of graphics card can draw slightly different noise.

## Good to know

- Stopped or failed? Run the same command again. Finished frames are kept in `OUT/.share`.
- Changed the scene? Choose a new folder under **More options**. The script refuses to mix old and new frames.
- The other computer's copy is in `~/helpagent-render/PROJECT`. Delete it when you are done.
- Files go through the VM. For a computer on your own network, add it to `~/.ssh/config` with its local address and put its
  short name in `--on` in place of `NAME=USER:PORT`. That is much quicker.
- Progress needs Help Agent installed on the Mac you start from. Without it the render still works.
