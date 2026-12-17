"""Preserve the current OCR visibility decision without blocking video on debug scans."""
import sys
from pathlib import Path
import time
import unittest
import numpy as np
from PIL import Image
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from utils.ocr_dialogue import OCRDialogueDetector


def expected_center_decision(image):
    a=np.asarray(image)
    if a.ndim!=3:return False
    coords=OCRDialogueDetector.DIALOGUE_BOX_COORDS
    region=a[max(0,coords['y']-5):min(a.shape[0],coords['y']+coords['height']+5),coords['x']:coords['x']+coords['width']]
    if not region.size:return False
    h,w=region.shape[:2];cy,cx=h//2,w//2
    center=region[max(0,cy-20):min(h,cy+20),max(0,cx-20):min(w,cx+20)]
    if not center.size:return False
    light=np.all(center>200,axis=2)
    text=np.all((center>80)&(center<130),axis=2)
    return np.sum(light)/light.size>.3 and np.sum(text)/text.size>.02


class OCRVisibility(unittest.TestCase):
    def detector(self):
        d=OCRDialogueDetector.__new__(OCRDialogueDetector)
        d.debug_color_detection=False
        return d

    def test_existing_decisions_and_debug_mode_are_preserved(self):
        d=self.detector()
        rng=np.random.default_rng(42)
        arrays=[np.zeros((160,240,3),dtype=np.uint8),np.full((160,240,3),255,dtype=np.uint8),rng.integers(0,256,(160,240,3),dtype=np.uint8)]
        dialogue=np.full((160,240,3),255,dtype=np.uint8)
        dialogue[120:128,108:120]=99
        arrays.append(dialogue)
        for index,a in enumerate(arrays):
            image=Image.fromarray(a)
            with self.subTest(sample=index):
                expected=expected_center_decision(image)
                self.assertEqual(d.is_dialogue_box_visible(image),expected)
                d.debug_color_detection=True
                self.assertEqual(d.is_dialogue_box_visible(image),expected)
                d.debug_color_detection=False
        self.assertTrue(d.is_dialogue_box_visible(Image.fromarray(dialogue)))
        self.assertFalse(d.is_dialogue_box_visible(None))
        self.assertFalse(d.is_dialogue_box_visible(Image.new('L',(240,160))))

    def test_normal_visibility_check_has_no_per_pixel_debug_pause(self):
        d=self.detector();image=Image.new('RGB',(240,160))
        durations=[]
        for _ in range(3):
            start=time.perf_counter();d.is_dialogue_box_visible(image);durations.append(time.perf_counter()-start)
        self.assertLess(sorted(durations)[1],.04,'Visibility check blocks frame production for over 40 ms')


if __name__=='__main__':unittest.main()
