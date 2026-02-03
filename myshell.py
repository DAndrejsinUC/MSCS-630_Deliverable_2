import os
import shlex
import signal
import subprocess
from dataclasses import dataclass
from typing import Dict, List


IS_WINDOWS = (os.name == "nt")


@dataclass
class Job:
    job_id: int
    pid: int
    cmdline: str
    process: subprocess.Popen
    status: str  # "Running", "Stopped", "Done"


class MiniShell:
    def __init__(self):
        self.jobs: Dict[int, Job] = {}
        self.next_job_id: int = 1

    # -----------------------
    # Main loop
    # -----------------------
    def run(self):
        while True:
            self._reap_done_jobs()

            try:
                prompt = f"{os.getcwd()} $ "
                line = input(prompt).strip()

            except KeyboardInterrupt:
                # Ctrl+C at prompt should NOT exit the shell
                print()
                continue

            except EOFError:
                # Ctrl+D exits (Linux/mac). Windows won't normally send EOF this way.
                print()
                break

            if not line:
                continue

            try:
                self.execute_line(line)
            except SystemExit:
                print("Exiting shell...")
                break

    # -----------------------
    # Input execution
    # -----------------------
    def execute_line(self, line: str):
        background = line.endswith("&")
        if background:
            line = line[:-1].strip()

        try:
            parts = shlex.split(line)
        except ValueError as e:
            print(f"Parse error: {e}")
            return

        if not parts:
            return

        cmd = parts[0]
        args = parts[1:]

        # Built-ins
        if self._is_builtin(cmd):
            self._run_builtin(cmd, args)
            return

        # External command
        self._run_external(parts, line, background)

    # -----------------------
    # Built-in commands
    # -----------------------
    def _is_builtin(self, cmd: str) -> bool:
        return cmd in {
            "cd", "pwd", "exit", "echo", "clear",
            "ls", "cat", "mkdir", "rmdir", "rm", "touch",
            "kill", "jobs", "fg", "bg"
        }

    def _run_builtin(self, cmd: str, args: List[str]):
        try:
            if cmd == "cd":
                self._cmd_cd(args)
            elif cmd == "pwd":
                self._cmd_pwd()
            elif cmd == "exit":
                raise SystemExit
            elif cmd == "echo":
                self._cmd_echo(args)
            elif cmd == "clear":
                self._cmd_clear()
            elif cmd == "ls":
                self._cmd_ls(args)
            elif cmd == "cat":
                self._cmd_cat(args)
            elif cmd == "mkdir":
                self._cmd_mkdir(args)
            elif cmd == "rmdir":
                self._cmd_rmdir(args)
            elif cmd == "rm":
                self._cmd_rm(args)
            elif cmd == "touch":
                self._cmd_touch(args)
            elif cmd == "kill":
                self._cmd_kill(args)
            elif cmd == "jobs":
                self._cmd_jobs()
            elif cmd == "fg":
                self._cmd_fg(args)
            elif cmd == "bg":
                self._cmd_bg(args)
        except Exception as e:
            print(f"{cmd}: {e}")

    def _cmd_cd(self, args: List[str]):
        target = args[0] if args else os.path.expanduser("~")
        os.chdir(target)

    def _cmd_pwd(self):
        print(os.getcwd())

    def _cmd_echo(self, args: List[str]):
        print(" ".join(args))

    def _cmd_clear(self):
        # Works in most terminals
        os.system("cls" if IS_WINDOWS else "clear")

    def _cmd_ls(self, args: List[str]):
        path = args[0] if args else "."
        try:
            entries = os.listdir(path)
            entries.sort()
            for name in entries:
                print(name)
        except FileNotFoundError:
            print(f"ls: cannot access '{path}': No such file or directory")

    def _cmd_cat(self, args: List[str]):
        if not args:
            print("cat: missing filename")
            return
        filename = args[0]
        try:
            with open(filename, "r", encoding="utf-8") as f:
                print(f.read(), end="")
        except FileNotFoundError:
            print(f"cat: {filename}: No such file")

    def _cmd_mkdir(self, args: List[str]):
        if not args:
            print("mkdir: missing directory name")
            return
        os.mkdir(args[0])

    def _cmd_rmdir(self, args: List[str]):
        if not args:
            print("rmdir: missing directory name")
            return
        os.rmdir(args[0])

    def _cmd_rm(self, args: List[str]):
        if not args:
            print("rm: missing filename")
            return
        os.remove(args[0])

    def _cmd_touch(self, args: List[str]):
        if not args:
            print("touch: missing filename")
            return
        filename = args[0]
        with open(filename, "a", encoding="utf-8"):
            os.utime(filename, None)

    def _cmd_kill(self, args: List[str]):
        if not args:
            print("kill: missing pid")
            return
        pid = int(args[0])
        try:
            # SIGTERM works in Python on Windows too, but may behave like terminate()
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            print(f"kill: ({pid}) - No such process")
        except PermissionError:
            print(f"kill: ({pid}) - Permission denied")

    # -----------------------
    # Job Control: jobs, fg, bg
    # -----------------------
    def _cmd_jobs(self):
        self._reap_done_jobs()
        for job_id, job in sorted(self.jobs.items()):
            print(f"[{job_id}] {job.pid} {job.status}\t{job.cmdline}")

    def _cmd_fg(self, args: List[str]):
        if not args:
            print("fg: missing job_id")
            return

        job_id = int(args[0])
        job = self.jobs.get(job_id)
        if not job:
            print(f"fg: job {job_id} not found")
            return

        print(job.cmdline)
        job.status = "Running"

        # On POSIX we can SIGCONT process group
        if not IS_WINDOWS:
            try:
                os.killpg(os.getpgid(job.pid), signal.SIGCONT)
            except Exception:
                pass

        # Wait in foreground, Ctrl+C should interrupt ONLY this job
        try:
            job.process.wait()
        except KeyboardInterrupt:
            self._interrupt_process(job.process)
            print()

        job.status = "Done"
        self._reap_done_jobs()

    def _cmd_bg(self, args: List[str]):
        if not args:
            print("bg: missing job_id")
            return

        job_id = int(args[0])
        job = self.jobs.get(job_id)
        if not job:
            print(f"bg: job {job_id} not found")
            return

        # "bg" (resume stopped) is mainly a POSIX job-control feature.
        if IS_WINDOWS:
            print("bg: resume stopped jobs is not fully supported on Windows")
            return

        try:
            os.killpg(os.getpgid(job.pid), signal.SIGCONT)
            job.status = "Running"
            print(f"[{job.job_id}] {job.pid} resumed in background")
        except ProcessLookupError:
            print("bg: process not found")

    # -----------------------
    # Running external programs
    # -----------------------
    def _run_external(self, parts: List[str], cmdline: str, background: bool):
        try:
            if IS_WINDOWS:
                # Windows-friendly new process group
                proc = subprocess.Popen(
                    parts,
                    creationflags=subprocess.CREATE_NEW_PROCESS_GROUP
                )
            else:
                # POSIX-friendly new process group/session
                proc = subprocess.Popen(
                    parts,
                    preexec_fn=os.setsid
                )
        except FileNotFoundError:
            print(f"{parts[0]}: command not found")
            return
        except Exception as e:
            print(f"Error starting process: {e}")
            return

        if background:
            job_id = self.next_job_id
            self.next_job_id += 1

            self.jobs[job_id] = Job(
                job_id=job_id,
                pid=proc.pid,
                cmdline=cmdline,
                process=proc,
                status="Running"
            )
            print(f"[{job_id}] {proc.pid}")
        else:
            # Foreground command: Ctrl+C should stop the child, not the shell
            try:
                proc.wait()
            except KeyboardInterrupt:
                self._interrupt_process(proc)
                print()

    # -----------------------
    # Process interruption (Ctrl+C behavior)
    # -----------------------
    def _interrupt_process(self, proc: subprocess.Popen):
        """
        Interrupt ONLY the foreground child process.
        """
        try:
            if IS_WINDOWS:
                # Best-effort interrupt on Windows:
                # CTRL_BREAK_EVENT works for many console apps started in a new process group.
                try:
                    proc.send_signal(signal.CTRL_BREAK_EVENT)
                except Exception:
                    proc.terminate()
            else:
                os.killpg(os.getpgid(proc.pid), signal.SIGINT)
        except Exception:
            try:
                proc.terminate()
            except Exception:
                pass

        # Ensure it's not left running
        try:
            proc.wait(timeout=2)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass

    # -----------------------
    # Job cleanup
    # -----------------------
    def _reap_done_jobs(self):
        done_ids = []

        for job_id, job in self.jobs.items():
            ret = job.process.poll()
            if ret is not None:
                job.status = "Done"
                done_ids.append(job_id)

        for job_id in done_ids:
            job = self.jobs[job_id]
            print(f"\n[{job_id}] Done\t{job.cmdline}")
            del self.jobs[job_id]


if __name__ == "__main__":
    shell = MiniShell()
    shell.run()
