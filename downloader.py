import asyncio
import os
import time
import logging
from typing import List, Set, Optional, Dict
from metainfo.torrent import Torrent
from tracker import HTTPTracker, UDPTracker
from peer import PeerConnection
from piece import PieceManager
from storage import DiskStorage, ResumeData

# Configure logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)


class BitTorrentDownloader:
    """
    Main BitTorrent client that orchestrates the entire download process.
    Manages trackers, multiple peers, and coordinates downloading.
    """
    
    def __init__(self, torrent_path: str, download_dir: str = "./downloads", max_peers: int = 50):
        """
        Initialize the downloader.
        
        Args:
            torrent_path: Path to .torrent file
            download_dir: Directory to save files
            max_peers: Maximum number of simultaneous peers
        """
        self.torrent = Torrent(torrent_path)
        self.peer_id = b'-PC0001-' + os.urandom(12)
        
        # Initialize components
        self.storage = DiskStorage(self.torrent, download_dir)
        self.resume = ResumeData(self.torrent)
        self.piece_manager = PieceManager(
            self.torrent,
            self.storage,
            self.resume,
            on_piece_complete=self._on_piece_complete
        )
        
        # Collect all available trackers (HTTP and UDP)
        self.trackers = self._collect_trackers()
        
        # Peer management
        self.max_peers = max_peers
        self.peer_connections: Dict[str, PeerConnection] = {}
        self.active_peers: Set[str] = set()
        
        # State
        self.downloading = False
        self.start_time = None
    
    def _collect_trackers(self) -> List:
        """Collect all available trackers (HTTP and UDP)"""
        trackers = []
        seen_urls = set()
        
        # Add main tracker
        if self.torrent.announce:
            url = self.torrent.announce
            if url not in seen_urls:
                if url.startswith('http'):
                    tracker = HTTPTracker(self.torrent, self.peer_id, port=6881)
                    tracker.announce_url = url
                    trackers.append(tracker)
                elif url.startswith('udp'):
                    try:
                        tracker = UDPTracker(self.torrent, self.peer_id, port=6881, tracker_url=url)
                        trackers.append(tracker)
                    except ValueError:
                        pass
                seen_urls.add(url)
        
        # Add trackers from announce_list
        if self.torrent.announce_list:
            for tier in self.torrent.announce_list:
                for url in tier:
                    if url not in seen_urls:
                        if url.startswith('http'):
                            tracker = HTTPTracker(self.torrent, self.peer_id, port=6881)
                            tracker.announce_url = url
                            trackers.append(tracker)
                        elif url.startswith('udp'):
                            try:
                                tracker = UDPTracker(self.torrent, self.peer_id, port=6881, tracker_url=url)
                                trackers.append(tracker)
                            except ValueError:
                                pass
                        seen_urls.add(url)
        
        return trackers
    
    def _on_piece_complete(self, piece_index: int) -> None:
        """Callback when a piece is completed"""
        progress = self.piece_manager.get_progress()
        percentage = progress['completion_percentage']
        logger.info(f"Piece {piece_index} completed - {percentage:.1f}%")
        
        if self.piece_manager.is_download_complete():
            logger.info("Download complete!")
            self._announce_stopped()
    
    async def start(self) -> None:
        """Start the download"""
        logger.info(f"Starting download: {self.torrent.name}")
        logger.info(f"Total size: {self.torrent.total_length / (1024*1024):.2f} MB")
        logger.info(f"Pieces: {self.torrent.num_pieces}")
        logger.info(f"Trackers: {len(self.trackers)}")
        
        self.downloading = True
        self.start_time = time.time()
        
        # Announce to trackers
        if len(self.trackers) == 0:
            logger.error("No trackers found")
            return
        
        all_peers = await self._announce_to_trackers()
        
        if not all_peers:
            logger.error("No peers found from any tracker")
            return
        
        logger.info(f"Found {len(all_peers)} unique peers")
        
        # Connect to peers
        await self._connect_to_peers(all_peers)
        
        if not self.active_peers:
            logger.warning("No active peer connections")
            return
        
        logger.info(f"Connected to {len(self.active_peers)} peers")
        
        # Main download loop
        await self._download_loop()
    
    async def _announce_to_trackers(self) -> List[tuple]:
        """Announce to all trackers and collect peers"""
        all_peers = []
        
        for tracker in self.trackers:
            try:
                if isinstance(tracker, UDPTracker):
                    resp = tracker.announce(event=2, downloaded=0, uploaded=0, left=self.torrent.total_length)
                else:
                    resp = tracker.announce(event='started')
                
                if resp and resp.peers:
                    all_peers.extend(resp.peers)
                    logger.debug(f"Got {len(resp.peers)} peers from tracker")
            except Exception as e:
                logger.debug(f"Tracker error: {e}")
        
        # Remove duplicates
        seen = set()
        unique_peers = []
        for peer in all_peers:
            if peer not in seen:
                seen.add(peer)
                unique_peers.append(peer)
        
        return unique_peers
    
    async def _connect_to_peers(self, peers: List[tuple]) -> None:
        """Connect to multiple peers simultaneously"""
        if not peers:
            return
        
        tasks = []
        for ip, port in peers[:self.max_peers]:
            peer_key = f"{ip}:{port}"
            if peer_key not in self.peer_connections:
                tasks.append(self._connect_to_peer(ip, port))
        
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
    
    async def _connect_to_peer(self, ip: str, port: int) -> Optional[PeerConnection]:
        """Connect to a single peer"""
        peer_key = f"{ip}:{port}"
        
        connection = PeerConnection(
            ip,
            port,
            self.torrent.infohash_bytes,
            self.peer_id,
            self.torrent.num_pieces,
            on_piece_received=self._on_block_received,
            on_peer_state_changed=self._on_peer_state_changed
        )
        
        if await connection.connect():
            self.peer_connections[peer_key] = connection
            self.active_peers.add(peer_key)
            logger.debug(f"Connected to {ip}:{port}")
            
            # Wait for bitfield
            for _ in range(5):
                await asyncio.sleep(1.0)
                if connection.state.have_pieces or connection.state.bitfield:
                    break
            
            # Update piece availability
            if connection.state.have_pieces:
                self.piece_manager.update_peer_availability(connection.state.have_pieces)
            elif connection.state.bitfield:
                num_pieces = self.torrent.num_pieces
                connection.state.set_bitfield(connection.state.bitfield, num_pieces)
                self.piece_manager.update_peer_availability(connection.state.have_pieces)
            
            # Send interested if peer has pieces we need
            if self._should_be_interested(connection):
                await connection.send_interested()
            
            return connection
        
        return None
    
    def _should_be_interested(self, connection: PeerConnection) -> bool:
        """Check if we should be interested in this peer"""
        missing_pieces = self.piece_manager.get_missing_pieces()
        peer_pieces = connection.state.have_pieces
        return bool(missing_pieces & peer_pieces)
    
    async def _on_block_received(self, piece_index: int, block_offset: int, block_data: bytes) -> None:
        """Callback when a block is received"""
        await self.piece_manager.handle_block_received(
            piece_index,
            block_offset,
            block_data
        )
    
    def _on_peer_state_changed(self, peer_state) -> None:
        """Callback when peer state changes (e.g., unchoked)"""
        pass
    
    async def _download_loop(self) -> None:
        """Main download loop"""
        progress_task = asyncio.create_task(self._progress_loop())
        
        try:
            while self.downloading and not self.piece_manager.is_download_complete():
                # Request blocks from all active peers
                tasks = []
                for peer_key in list(self.active_peers):
                    connection = self.peer_connections.get(peer_key)
                    if connection and connection.is_connected():
                        tasks.append(self._request_blocks_from_peer(connection))
                
                if tasks:
                    await asyncio.gather(*tasks, return_exceptions=True)
                
                await asyncio.sleep(0.1)
                
                # Cleanup disconnected peers
                self._cleanup_disconnected_peers()
                
                # Re-announce if no active peers
                if not self.active_peers:
                    logger.info("No active peers, re-announcing...")
                    all_peers = await self._announce_to_trackers()
                    if all_peers:
                        await self._connect_to_peers(all_peers)
        
        finally:
            progress_task.cancel()
            await self._cleanup()
    
    async def _request_blocks_from_peer(self, connection: PeerConnection) -> None:
        """Request blocks from a peer (if not choked)"""
        if not connection.is_connected() or connection.state.am_choked:
            return
        
        # Check if we should be interested
        if not connection.state.am_interested:
            if self._should_be_interested(connection):
                await connection.send_interested()
            return
        
        # Limit concurrent requests per peer
        max_pending = 5
        if connection.state.count_pending_requests() >= max_pending:
            return
        
        # Get next block
        available_pieces = connection.state.have_pieces
        block = self.piece_manager.get_next_block(available_pieces)
        
        if block:
            success = await connection.send_request(
                block.piece_index,
                block.offset,
                block.length
            )
            if not success:
                self.piece_manager.picker.mark_block_failed(block)
    
    async def _progress_loop(self) -> None:
        """Progress reporting loop"""
        try:
            while True:
                await asyncio.sleep(5)
                
                if not self.downloading:
                    break
                
                progress = self.piece_manager.get_progress()
                elapsed = time.time() - self.start_time if self.start_time else 0
                
                completed = progress['completed_pieces']
                total = progress['total_pieces']
                percentage = progress['completion_percentage']
                
                if elapsed > 0:
                    speed = (completed * self.torrent.piece_length) / elapsed
                    speed_mb = speed / (1024 * 1024)
                    remaining = total - completed
                    if speed > 0:
                        eta = remaining * self.torrent.piece_length / speed
                        eta_str = f"{int(eta)}s"
                    else:
                        eta_str = "?"
                else:
                    speed_mb = 0
                    eta_str = "?"
                
                logger.info(f"Progress: {completed}/{total} ({percentage:.1f}%) | "
                           f"Speed: {speed_mb:.2f} MB/s | "
                           f"Peers: {len(self.active_peers)} | "
                           f"ETA: {eta_str}")
        
        except asyncio.CancelledError:
            pass
    
    def _cleanup_disconnected_peers(self) -> None:
        """Remove disconnected peers"""
        to_remove = []
        for peer_key, connection in self.peer_connections.items():
            if not connection.is_connected():
                to_remove.append(peer_key)
        
        for peer_key in to_remove:
            self.active_peers.discard(peer_key)
            del self.peer_connections[peer_key]
    
    async def _cleanup(self) -> None:
        """Clean up resources"""
        self.downloading = False
        
        # Close all connections
        tasks = []
        for connection in self.peer_connections.values():
            tasks.append(connection.close())
        
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        
        # Close storage
        self.storage.close()
    
    def _announce_stopped(self) -> None:
        """Announce stopped to all trackers"""
        try:
            progress = self.piece_manager.get_progress()
            downloaded = progress['completed_pieces'] * self.torrent.piece_length
            for tracker in self.trackers:
                try:
                    if isinstance(tracker, UDPTracker):
                        tracker.announce(event=3, downloaded=downloaded, uploaded=0, left=0)
                    else:
                        tracker.announce(event='stopped', downloaded=downloaded)
                except Exception:
                    pass
        except Exception as e:
            logger.error(f"Error announcing stopped: {e}")
    
    async def stop(self) -> None:
        """Stop the download"""
        self.downloading = False
        await self._cleanup()


async def main():
    """Main entry point"""
    import sys
    
    if len(sys.argv) < 2:
        print("Usage: python downloader.py <torrent_file> [download_dir]")
        sys.exit(1)
    
    torrent_path = sys.argv[1]
    download_dir = sys.argv[2] if len(sys.argv) > 2 else "./downloads"
    
    downloader = BitTorrentDownloader(torrent_path, download_dir)
    
    try:
        await downloader.start()
    except KeyboardInterrupt:
        logger.info("Stopping download...")
        await downloader.stop()


if __name__ == "__main__":
    asyncio.run(main())
