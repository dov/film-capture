#!/usr/bin/python

######################################################################
#  A program that streams through hdmi and gstreamer, and
#  captures throug gphoto2.
#
#  2024-11-28 Thu
#  Dov Grobgeld <dov.grobgeld@gmail.com>
######################################################################

import gi
import os
import time
from PIL import Image
import numpy as np
import argparse

os.environ['GI_TYPELIB_PATH'] = '/home/dov/github/giv-widgets/'

gi.require_version('Giv', '1.0')
gi.require_version('Gst', '1.0')
gi.require_version('GdkPixbuf', '2.0')
gi.require_version('Gtk', '3.0')
from gi.repository import Gst, GdkPixbuf, GLib, Giv, Gtk, Gdk

class GTKApp:
    def __init__(self,
                 first_idx = 0,
                 device='/dev/video3',
                 do_nv2=False):
        # Initialize GTK
        self.window = Gtk.Window()
        self.window.connect("destroy", Gtk.main_quit)
        self.window.set_default_size(800, 600)
        self.frame_id = 0
        self.capture_id = first_idx
        self.device = device
        self.do_nv2 = do_nv2
        self.orientation = 0
        self.negative = False

        # Create a GTK DrawingArea widget
        self.giv = Giv.ImageViewer.new_from_file('frame_0000.png')

        self.window.add(self.giv)

        # Initialize GStreamer
        Gst.init(None)

        # Create GStreamer pipeline
        if self.do_nv2:
          gst_cmd = f'v4l2src device={self.device} ! video/x-raw,format=NV12 ! videoconvert ! video/x-raw,format=RGB ! appsink name=sink'
        else:
          gst_cmd = f"v4l2src device={self.device} ! jpegdec ! videoconvert ! video/x-raw,format=RGB ! appsink name=sink"
        print(gst_cmd)
        self.pipeline = Gst.parse_launch(gst_cmd)

        # Get the appsink element
        sink = self.pipeline.get_by_name("sink")
        sink.set_property("emit-signals", True)
        sink.set_property("sync", False)
        sink.connect("new-sample", self.on_new_sample, None)

        # Get the bus and set up message handling
        bus = self.pipeline.get_bus()
        bus.add_signal_watch()
        bus.connect("message", self.on_message)

        # Start playing the pipeline
        self.pipeline.set_state(Gst.State.PLAYING)

        # Add a global keyboard handler on keypress event for the window
        self.window.add_events(Gdk.EventMask.KEY_PRESS_MASK)
        self.window.connect("key-press-event", self.on_key_press_event)

        # Focus the window to receive keypress events
        self.window.set_focus()

        # Show the GTK window
        self.window.show_all()

    def on_key_press_event(self, widget, event):
        key = event.keyval
        if key == Gdk.KEY_Escape:
            self.pipeline.set_state(Gst.State.NULL)
            Gtk.main_quit()
        elif key == Gdk.KEY_space:
            # Save the current frame to disk
            print("Saving frame to disk...")
            self.save_frame_to_disk()
        elif key == Gdk.KEY_c:
            # Capture a new frame
            print("Capturing a new frame...")
            self.capture_frame()
        elif key == Gdk.KEY_r:
            # Capture a new frame
            print("Rotate image...")
            self.orientation = (self.orientation + 1) % 4
        elif key == Gdk.KEY_n:
            # Capture a new frame
            print("Inverting")
            self.negative = not self.negative
        elif key == Gdk.KEY_1:
            # Reset index of image to 1
            print("Setting index to 1")
            self.frame_id = self.capture_id = 1

    def save_frame_to_disk(self):
        # Get the current time in milliseconds
        filename = f"frame_{self.frame_id:03d}.png"
        self.frame_id += 1
        self.last_pixbuf.savev(filename, "png", [], [])
        print(f"Saved frame to {filename}")

    def capture_frame(self):
        # Use gphoto2 to capture a frame
        filename = f"capture_{self.capture_id:03d}.CR3"
        preview_filename = f"preview_{self.capture_id:03d}.jpg"
        self.capture_id += 1
        self.last_pixbuf.savev(preview_filename, "jpeg", [], [])
        os.system(f"gphoto2 --force-overwrite --capture-image-and-download --filename {filename}")

    def on_message(self, bus, message):
        t = message.type
        if t == Gst.MessageType.EOS:
            print("End-of-stream")
            self.pipeline.set_state(Gst.State.NULL)
            Gtk.main_quit()
        elif t == Gst.MessageType.ERROR:
            err, debug = message.parse_error()
            print(f"Error: {err}, {debug}")
            self.pipeline.set_state(Gst.State.NULL)
            Gtk.main_quit()

    def convert_negative_to_positive(self, image):
        """
        Convert a 24-bit RGB numpy array from a photo negative to a balanced RGB image.
    
        Parameters:
        image (numpy.ndarray): Input image as a 24-bit RGB numpy array.
    
        Returns:
        numpy.ndarray: Balanced RGB image.
        """
        # Step 1: Invert the colors
        image = (255 - image).astype(float)
    
        # Try to adjust colors
        image[:, :, 0] /= 0.6
        image[:, :, 1] /= 0.8
        image[:, :, 2] /= 0.9

        # Step 2: Adjust brightness and contrast
        # Here we use a simple linear transformation for demonstration purposes.
        # You can fine-tune the alpha (contrast) and beta (brightness) values as needed.
        alpha = 1.2  # Contrast control (1.0-3.0)
        beta = -80   # Brightness control (-100 to 100)
    
        return np.clip(alpha * image + beta, 0, 255).astype(np.uint8)
    

    def convert_negative_to_positive1(self, image):
        '''Version from github/rbnvrw/pyneg'''
        edge_color = np.mean(np.percentile(image, 99.5, axis=0), axis=0)
    
        # divide entire image by edge color
        image = np.divide(image, edge_color)
    
        min_px = np.percentile(image, 0.7)
        image = image - min_px
        image[image<0] = 0
        max_px = np.percentile(image, 99.7)
        image /= max_px
        image[image>1] = 1
        image = 1 - image
    
        # image corrections
        image[:, :, 0] /= 0.6
        image[:, :, 1] /= 0.8
        image[:, :, 2] /= 0.9
    
        # auto gamma correction
        x = np.mean(image)
        gamma = np.log(1/2)/np.log(x)
        image = image**gamma
    
        min_px = np.percentile(image, 0.7)
        image = image - min_px
        image[image<0] = 0
        max_px = np.percentile(image, 99.7)
        image /= max_px
        image[image>1] = 1

        return (image*255).astype(np.uint8)
      

    def on_new_sample(self, sink, data):
        sample = sink.emit("pull-sample")
        buf = sample.get_buffer()
        caps = sample.get_caps()
        structure = caps.get_structure(0)
        width = structure.get_value("width")
        height = structure.get_value("height")
    
        # Extract the frame data
        success, map_info = buf.map(Gst.MapFlags.READ)
        if not success:
            return Gst.FlowReturn.ERROR
    
        # Convert the frame data to a numpy array
        frame_data = np.frombuffer(map_info.data, np.uint8).reshape((height, width, 3))
        if self.negative:
            frame_data = self.convert_negative_to_positive(frame_data)
        # TBD allow rotation
        if self.orientation == 1:
            frame_data = np.rot90(frame_data, k=1)
        elif self.orientation == 2:
            frame_data = np.rot90(frame_data, k=2)
        elif self.orientation == 3:
            frame_data = np.rot90(frame_data, k=3)
        height,width,_ = frame_data.shape

        # Debugging: Check the first few pixels
    #    print(f"First pixel values: {frame_data[0, 0]}")
        if all(tuple(frame_data[i,0])!=(7,7,7) for i in range(10)):
    
            # Create a GdkPixbuf from the frame data
            pixbuf = GdkPixbuf.Pixbuf.new_from_data(
                frame_data.tobytes(),
                GdkPixbuf.Colorspace.RGB,
                False,
                8,
                width,
                height,
                width * 3
            )
            self.last_pixbuf = pixbuf
            self.giv.set_image(self.last_pixbuf)
            time.sleep(1.0/15)

    
#            timestamp = int((time.time()-time0)*1000)
#            filename = f"frame_{timestamp}.png"
#            pixbuf.savev(filename, "png", [], [])
#    
#    #        # Create an Image from the numpy array
#    #        image = Image.fromarray(frame_data, 'RGB')
#    #    
#    #        # Save the Image to disk
#    #        image.save(filename)
#    #        print(f"Saved frame to {filename}")
        
            buf.unmap(map_info)
    
            
        return Gst.FlowReturn.OK
    
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description='capture film')
    parser.add_argument('--idx',
                        dest='first_idx',
                        action='store',
                        type=int,
                        default=1)
    parser.add_argument('-d','--device',
                        dest='device',
                        action='store',
                        type=str,
                        default='/dev/video3')
    parser.add_argument('--nv2',
                        dest='do_nv2',
                        action='store_true',
                        )
    args = parser.parse_args()
    
    # Create the GTK application
    app = GTKApp(
      first_idx = args.first_idx,
      device = args.device,
      do_nv2 = args.do_nv2
    )

    # Run the GTK main loop
    Gtk.main()

