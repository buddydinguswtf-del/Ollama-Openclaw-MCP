
import tkinter as tk, subprocess, os, sys, argparse
p=argparse.ArgumentParser(); p.add_argument('--timeout',type=int,default=60); p.add_argument('--dry-run',action='store_true'); a=p.parse_args()
HOME=os.path.expanduser('~')
result={'choice':None}
root=tk.Tk(); root.title('Start AI services?'); root.attributes('-topmost',True)
root.geometry('460x230'); root.resizable(False,False)
msg=tk.Label(root,text='Start AI services?\n\nYes: PC agent, OpenClaw, NPU agent, Ollama + widget.\nNo: start nothing (clean session for Fortnite).\nNote: No also means Muse cannot reach this PC\nuntil you run ai_services_start.bat manually.',justify='left',padx=16,pady=10)
msg.pack()
count=tk.Label(root,text=''); count.pack()
def choose(c):
    result['choice']=c; root.destroy()
btns=tk.Frame(root); btns.pack(pady=10)
tk.Button(btns,text='Yes - start AI',width=16,command=lambda:choose('yes')).pack(side='left',padx=8)
tk.Button(btns,text='No - Fortnite / clean',width=20,command=lambda:choose('no')).pack(side='right',padx=8)
remaining=[a.timeout]
def tick():
    count.config(text=f'Defaulting to Yes in {remaining[0]}s...')
    if remaining[0]<=0:
        choose('yes'); return
    remaining[0]-=1; root.after(1000,tick)
tick(); root.mainloop()
choice=result['choice'] or 'yes'
with open(os.path.join(HOME,'ai_prompt_last.log'),'a') as f: f.write(f"choice={choice} dry_run={a.dry_run}\n")
print('choice',choice,'dry_run',a.dry_run)
if choice=='yes' and not a.dry_run:
    subprocess.Popen(['cmd','/c',os.path.join(HOME,'ai_services_start.bat')],creationflags=0x08000000)
