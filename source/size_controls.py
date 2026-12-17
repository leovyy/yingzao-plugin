"""Separate aspect ratio, resolution tier, and the exact pixels sent to the API."""
import tkinter as tk
from tkinter import ttk
from output_size import RATIOS,RESOLUTIONS,pixels_for,ratio_for_size,normalize_size,canonical_ratio

def presets(ratio):
    result={}
    for key in RESOLUTIONS:
        try:result[key]=pixels_for(ratio,key)
        except ValueError:pass
    return result

class SizeControls(ttk.Frame):
    def __init__(self,parent,output):
        super().__init__(parent)
        self.output=output;self.guard=False;self.error=''
        self.ratio=tk.StringVar(value='1:1');self.resolution=tk.StringVar(value='1K');self.hint=tk.StringVar()
        self.ratio_picker=ttk.Combobox(self,textvariable=self.ratio,values=RATIOS,state='readonly',width=27)
        self.resolution_picker=ttk.Combobox(self,textvariable=self.resolution,values=(*RESOLUTIONS,'自定义像素','服务默认'),state='readonly',width=27)
        self.pixel_picker=ttk.Combobox(self,textvariable=output,state='normal',width=27)
        for row,(label,widget) in enumerate((('画面比例',self.ratio_picker),('分辨率',self.resolution_picker),('像素宽 × 高',self.pixel_picker))):
            ttk.Label(self,text=label).grid(row=row,column=0,sticky='w',pady=3)
            widget.grid(row=row,column=1,sticky='ew',padx=7,pady=3)
        self.columnconfigure(1,weight=1)
        ttk.Label(self,textvariable=self.hint,style='Hint.TLabel',wraplength=350).grid(row=3,columnspan=2,sticky='w',pady=3)
        self.tokens=[(output,output.trace_add('write',self.from_pixels)),(self.ratio,self.ratio.trace_add('write',self.from_choices)),(self.resolution,self.resolution.trace_add('write',self.from_choices))]
        self.bind('<Destroy>',self.dispose,add='+');self.from_pixels()
    def dispose(self,event):
        if event.widget is not self:return
        for var,token in self.tokens:var.trace_remove('write',token)
        self.tokens=[]
    def size_value(self):
        from ui_text import SIZES
        return normalize_size(SIZES.get(self.output.get(),self.output.get()))
    def update_hint(self,value):
        self.error=''
        if value=='auto':self.hint.set('比例和像素由服务决定；选择具体分辨率后可固定比例。')
        else:self.hint.set('实际提交：'+value.replace('x',' × ')+' 像素。K为长边档位，按16像素对齐并保持精确比例；尺寸须服务支持。')
    def from_pixels(self,*args):
        if self.guard:return
        self.guard=True
        try:
            value=self.size_value();ratio=ratio_for_size(value)
            ratio=next((r for r in RATIOS if canonical_ratio(r)==ratio),ratio)
            self.ratio.set(ratio)
            tier='服务默认' if value=='auto' else next((key for key,pixels in presets(ratio).items() if pixels==value),'自定义像素')
            self.resolution.set(tier);self.output.set(value)
            self.ratio_picker.configure(state='disabled' if value=='auto' else 'readonly')
            self.pixel_picker.configure(values=tuple(presets(ratio).values()) if value!='auto' else ('auto',))
            self.update_hint(value)
        except ValueError as exc:self.error=str(exc);self.hint.set(self.error)
        finally:self.guard=False
    def from_choices(self,*args):
        if self.guard:return
        self.guard=True
        try:
            tier=self.resolution.get();ratio=self.ratio.get()
            if tier=='服务默认':
                self.output.set('auto');self.ratio.set('服务默认');self.ratio_picker.configure(state='disabled');self.update_hint('auto');return
            self.ratio_picker.configure(state='readonly')
            if ratio=='服务默认':ratio='1:1';self.ratio.set(ratio)
            if tier=='自定义像素':
                value=self.size_value()
                if ratio_for_size(value)!=canonical_ratio(ratio):
                    edge=max(map(int,value.split('x')));value=pixels_for(ratio,edge);self.output.set(value)
            else:value=pixels_for(ratio,tier);self.output.set(value)
            self.pixel_picker.configure(values=tuple(presets(ratio).values()))
            self.update_hint(value)
        except ValueError as exc:self.error=str(exc);self.hint.set(self.error)
        finally:self.guard=False
    def validate(self):
        if self.error:raise ValueError(self.error)
        value=self.size_value()
        if value!='auto' and ratio_for_size(value)!=canonical_ratio(self.ratio.get()):raise ValueError('画面比例与像素不一致，请重新选择分辨率。')
        return value
