"""Result-first transparent tiles and short, cancellable cutout movement."""
import math
import time
import tkinter as tk
from tkinter import ttk
from PIL import ImageTk
from tools_visuals import checker_preview


def flight_position(start,end,progress):
    t=max(0,min(1,progress));ease=1-(1-t)**3
    return (start[0]+(end[0]-start[0])*ease,
            start[1]+(end[1]-start[1])*ease-math.sin(math.pi*t)*45)


class CutoutGallery(ttk.Frame):
    def __init__(self,parent,select):
        super().__init__(parent)
        self.select=select;self.photos={};self.positions={};self.selected=None
        self.canvas=tk.Canvas(self,bg='#f3f1f8',highlightthickness=0,takefocus=True)
        bar=ttk.Scrollbar(self,orient='vertical',command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=bar.set)
        bar.pack(side='right',fill='y');self.canvas.pack(fill='both',expand=True)
        self.canvas.bind('<Button-1>',self.click)
        self.canvas.bind('<MouseWheel>',lambda e:self.canvas.yview_scroll(-int(e.delta/120),'units'))
        self.items=[];self.canvas.bind('<Configure>',lambda e:self.draw(self.items))

    def draw(self,items):
        self.items=items;self.canvas.delete('all');self.photos={};self.positions={}
        width=max(220,self.canvas.winfo_width());columns=max(1,int(width//210));gap=12
        cell=(width-gap*(columns+1))/columns;cell=max(150,cell);height=160
        if not items:
            self.canvas.create_text(width/2,130,text='透明控件会逐个出现在这里',fill='#453963',font=('Microsoft YaHei UI',14,'bold'))
            self.canvas.create_text(width/2,176,text='左边放入图片，即可开始切出\n点选控件后可复制、保存或精修',justify='center',fill='#716783',font=('Microsoft YaHei UI',11))
        for slot,(index,name,image,quality) in enumerate(items):
            x=gap+(slot%columns)*(cell+gap);y=gap+(slot//columns)*(height+gap)
            selected=index==self.selected
            self.canvas.create_rectangle(x,y,x+cell,y+height,fill='#ffffff',outline='#8870bd' if selected else '#e2dcec',width=2 if selected else 1,tags=('tile',f'item:{index}'))
            photo=checker_preview(image,self,(max(64,int(cell-18)),96));self.photos[index]=photo
            self.canvas.create_image(x+cell/2,y+55,image=photo,tags=('tile',f'item:{index}'))
            self.canvas.create_text(x+10,y+118,text=name[:20],anchor='w',fill='#302742',font=('Microsoft YaHei UI',10,'bold'),tags=('tile',f'item:{index}'))
            self.canvas.create_text(x+10,y+143,text=f'{image.width} × {image.height}  · '+('需检查边缘' if quality else '透明 PNG'),anchor='w',fill='#8a6942' if quality else '#71708a',font=('Microsoft YaHei UI',9),tags=('tile',f'item:{index}'))
            self.positions[index]=(x+cell/2,y+55)
        self.canvas.configure(scrollregion=(0,0,width,max(self.canvas.winfo_height(),math.ceil(len(items)/columns)*(height+gap)+gap)))

    def click(self,event):
        items=self.canvas.find_overlapping(self.canvas.canvasx(event.x),self.canvas.canvasy(event.y),self.canvas.canvasx(event.x),self.canvas.canvasy(event.y))
        for item in reversed(items):
            for tag in self.canvas.gettags(item):
                if tag.startswith('item:'):
                    self.selected=int(tag.split(':')[1]);self.select(self.selected);self.draw(self.items);return

    def destination(self,index):
        point=self.positions.get(index)
        if not point:return None
        return (self.canvas.winfo_rootx()+point[0]-self.canvas.canvasx(0),
                self.canvas.winfo_rooty()+point[1]-self.canvas.canvasy(0))


class CutoutMotion:
    def __init__(self,window):
        self.window=window;self.timer=None;self.ghost=None;self.photo=None

    def close(self):
        if self.timer:
            try:self.window.after_cancel(self.timer)
            except tk.TclError:pass
        self.timer=None
        if self.ghost:
            try:self.ghost.destroy()
            except tk.TclError:pass
        self.ghost=None;self.photo=None

    def play(self,image,start,end):
        self.close()
        if not end or not self.window.winfo_ismapped():return
        if float(self.window.attributes('-alpha'))<.01:return
        picture=image.copy();picture.thumbnail((112,112))
        self.ghost=tk.Toplevel(self.window);self.ghost.overrideredirect(True)
        self.ghost.configure(bg='#ff00ff')
        try:self.ghost.attributes('-transparentcolor','#ff00ff')
        except tk.TclError:
            self.close();return
        self.photo=ImageTk.PhotoImage(picture,master=self.ghost)
        tk.Label(self.ghost,image=self.photo,bg='#ff00ff',borderwidth=0).pack()
        began=time.monotonic()
        def frame():
            if not self.ghost:return
            t=min(1,(time.monotonic()-began)/.44)
            x,y=flight_position(start,end,t)
            self.ghost.geometry(f'{picture.width}x{picture.height}{round(x-picture.width/2):+d}{round(y-picture.height/2):+d}')
            if t>=1:self.close()
            else:self.timer=self.window.after(16,frame)
        frame()
