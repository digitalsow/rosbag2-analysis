"""Print-ready diagnostic plates from the same data as the survey workbook."""
import math

import matplotlib as mpl
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.patches import Patch
import numpy as np


NAVY, TEAL, ORANGE, GRAY = '#16344e', '#007d79', '#ba4f22', '#627686'


def plate(title, note, figsize):
    fig = plt.figure(figsize=figsize)
    fig.text(.046, .965, 'BORIS KLUGE     /     MESSFAHRTEN 2026', size=10, color=TEAL, weight='bold')
    fig.text(.045, .928, title, size=21, color=NAVY, weight='bold')
    fig.text(.046, .901, note, size=11, color=GRAY)
    return fig


def save(fig, path):
    fig.savefig(path, facecolor='white', dpi=155)
    plt.close(fig)


def atlas(folder, plots):
    rows = math.ceil(len(plots)/5)
    fig = plate('Routen der Heckantenne', 'Norden oben   /   UTM 33N   /   lokaler Maßstab je Feld   /   je UTC-Sekunde der erste Fix und je Abschnitt der Endpunkt', (15, 17))
    gs = fig.add_gridspec(rows,5,left=.045,right=.96,top=.858,bottom=.07,wspace=.15,hspace=.50)
    for i, (label, day, trace, pos) in enumerate(plots):
        ax = fig.add_subplot(gs[i//5,i%5])
        ax.set_title(label+'   '+day,loc='left',size=10,weight='bold',color=NAVY,pad=5)
        ax.set_facecolor('#f0f5f8')
        ax.set_xticks([])
        ax.set_yticks([])
        if not trace:
            ax.text(.5,.5,'Kein gültiger Fix' if pos.get('valid')==0 else 'Keine belegte Route',
                    ha='center', color=GRAY, fontsize=9, transform=ax.transAxes)
            continue
        x,y = [np.concatenate(v) for v in zip(*trace)]
        dx=max(1.,np.ptp(x)*1.25,np.ptp(y)*2.12)
        midx,midy=(x.min()+x.max())/2,(y.min()+y.max())/2
        ax.set_xlim(midx-dx/2,midx+dx/2)
        ax.set_ylim(midy-.34*dx,midy+.34*dx)
        ax.set_aspect('equal',adjustable='datalim')
        for xx, yy in trace:
            ax.plot(xx, yy, lw=1.5, color=TEAL, zorder=2)
        ax.scatter(x[0],y[0],s=39,facecolor='white',edgecolor=NAVY,lw=1.4,zorder=3)
        ax.scatter(x[-1],y[-1],s=22,color=ORANGE,marker='x',lw=1.6,zorder=4)
        scale=max(10.**p*u for p in range(-2,8) for u in (1,2,5) if 10.**p*u<=.28*dx)
        ax.plot([.06,.06+scale/dx],[.08,.08],color=NAVY,lw=2,transform=ax.transAxes)
        ax.text(.08+scale/dx,.08,f'{scale:g} m',ha='left',va='center',transform=ax.transAxes,size=8,color=NAVY)
    fig.text(.045,.03,'Kreis   Start       ×   Ende          Unterbrechungen bleiben offen. Bei kurzen Wegen kann Positionsrauschen das Bild prägen.',color=NAVY,fontsize=11)
    save(fig,folder/'Routen.png')


def availability(folder, sheets, plots):
    names = sheets['Sensoren']['cols'][2:]
    keep = [i for i in range(len(names)) if any(r[i+2] for r in sheets['Sensoren']['rows'])]
    matrix = [[0 if row[i+2] is None else 1 if row[i+2]==0 else 2 for i in keep]
              for row in sheets['Sensoren']['rows']]
    fig = plate('Welche Messreihen liegen vor?', 'Pro Feld ein ausgewähltes Topic. Eine belegte Zelle bedeutet mindestens eine Nachricht im Aufzeichnungsverzeichnis.', (15, 14))
    colors = ['#e5ebf0','#efb974',TEAL]
    ax = fig.add_axes([.13,.14,.83,.68])
    ax.imshow(matrix,cmap=mpl.colors.ListedColormap(colors),vmin=0,vmax=2,aspect='auto',interpolation='nearest')
    ax.set_xticks(range(len(keep)),[names[i] for i in keep],rotation=53,ha='right',size=10)
    ax.set_yticks(range(len(plots)),[f'{b}    {d}' for b,d,_,_ in plots],size=10)
    ax.set_xticks(np.arange(len(keep)+1)-.5,minor=True)
    ax.set_yticks(np.arange(len(plots)+1)-.5,minor=True)
    ax.grid(which='minor',color='white',lw=1.5)
    for i in range(1,len(plots)):
        if plots[i][1]!=plots[i-1][1]:
            ax.axhline(i-.5,color=NAVY,lw=1.2)
    fig.legend(handles=[Patch(color=c,label=t) for c,t in zip(colors,['Nicht gelistet','Gelistet, leer','Mit Daten'])],
               loc='upper left',bbox_to_anchor=(.04,.882),ncol=3,frameon=False,fontsize=11)
    fig.text(.045,.028,'B01 bis B34 entsprechen dem Blatt Fahrten. Die vollständigen Namen und ROS-Typen stehen im Blatt Topics.',color=GRAY,fontsize=10)
    save(fig,folder/'Sensoren.png')


def clocks(folder, plots):
    fig = plate('Zeitstempel und Geschwindigkeit', 'Heck-GNSS   /   links alle vorhandenen Zeitwerte   /   rechts dieselben gültigen Positionspaare mit zwei positiven Zeitabständen', (15,14))
    left,right=fig.subplots(1,2)
    fig.subplots_adjust(left=.14,bottom=.09,right=.92,top=.797,wspace=.36)
    for ax,key,title in [(left,'repeats','Wiederholte Zeitwerte'),(right,'speed10','Paare mit mindestens 10 m/s')]:
        ax.set_title(title,loc='left',fontweight='bold',fontsize=13,pad=14)
        ax.set_xscale('symlog',linthresh=1)
        ax.set_xlim(-.12, max(10,max((p.get(k,{}).get(key,0) for _,_,_,p in plots for k in ('rec','hdr')),default=1)*2))
        ticks=[0,1,10,100,1000,10000]
        ax.set_xticks([x for x in ticks if x<ax.get_xlim()[1]])
        ax.xaxis.set_major_formatter(mpl.ticker.StrMethodFormatter('{x:g}'))
        ax.grid(axis='x',color='#d5dee5',lw=.8)
        ax.set_yticks(range(len(plots)),[f'{b}    {d}' for b,d,_,_ in plots],size=10)
        ax.set_ylim(len(plots)-.4,-.6)
        for i,(_,_,_,p) in enumerate(plots):
            if i%2==0:
                ax.axhspan(i-.48,i+.48,color='#f2f6f8',zorder=-1)
            if key not in p.get('hdr',{}):
                ax.text(.05,i,'ohne Vergleich',color=GRAY,va='center',fontsize=9)
                continue
            for k,off,c in [('rec',-.14,NAVY),('hdr',.14,ORANGE)]:
                n=p[k][key]
                ax.scatter(n,i+off,s=24,color=c,zorder=3)
    fig.legend(handles=[Line2D([],[],color=c,marker='o',ls='',label=t) for c,t in [(NAVY,'Aufzeichnungszeit'),(ORANGE,'Header-Zeit')]],
               loc='upper left',bbox_to_anchor=(.04,.887),ncol=2,frameon=False,fontsize=11)
    fig.text(.045,.033,'Anzahlen je Aufzeichnung, ab 1 logarithmisch. Die Schwelle dient der Prüfung. Die Punkte beschreiben keine gemessenen Schiffshöchstgeschwindigkeiten.',color=GRAY,size=10)
    save(fig,folder/'Zeitvergleich.png')


def draw(folder,sheets,plots):
    folder.mkdir(exist_ok=True,parents=True)
    style={'axes.spines.'+k:False for k in ('top','right','bottom','left')}
    with mpl.rc_context({**style,'text.color':NAVY,'xtick.color':NAVY,'ytick.color':NAVY,
                         'xtick.major.size':0,'ytick.major.size':0,'xtick.minor.size':0,'ytick.minor.size':0}):
        availability(folder,sheets,plots)
        atlas(folder,plots)
        clocks(folder,plots)
