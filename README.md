# BitTorrent Client

A Python implementation of a BitTorrent client that supports downloading files using the BitTorrent protocol.

## Overview

This client implements the core BitTorrent protocol including:
- Bencode encoding/decoding
- Torrent file parsing and infohash calculation
- HTTP and UDP tracker communication
- Peer-to-peer connections with handshake
- Piece and block management with rarest-first strategy
- Hash validation and disk storage
- Resume capability

## BitTorrent Protocol

### Architecture

BitTorrent is a peer-to-peer file sharing protocol that breaks files into pieces and distributes them across multiple peers. The protocol consists of several components:

1. **Torrent File (.torrent)**: Contains metadata about the files to be shared
   - Info hash: SHA-1 hash of the `info` dictionary (bencoded)
   - Piece hashes: SHA-1 hashes for each piece
   - Tracker URLs: Servers that coordinate peer discovery
   - File information: Names, sizes, and structure

2. **Tracker**: Centralized server that helps peers find each other
   - HTTP Trackers: Use HTTP GET requests
   - UDP Trackers: Use UDP protocol (more efficient)
   - Returns list of peer IP addresses and ports

3. **Peers**: Other clients sharing the same torrent
   - Exchange pieces via TCP connections
   - Use choking/unchoking for bandwidth management
   - Implement rarest-first piece selection

4. **Pieces and Blocks**:
   - Files are divided into pieces (typically 256KB - 4MB)
   - Pieces are divided into blocks (typically 16KB)
   - Each piece has a SHA-1 hash for verification

### Protocol Flow

1. **Parse Torrent**: Extract metadata and calculate infohash
2. **Announce to Tracker**: Get list of peers
3. **Connect to Peers**: Establish TCP connections and perform handshake
4. **Exchange Bitfields**: Learn which pieces each peer has
5. **Request Pieces**: Use rarest-first strategy to request blocks
6. **Validate and Store**: Verify piece hashes and write to disk
7. **Resume**: Save progress to resume downloads later

### Message Types

- **Handshake**: Initial connection establishment
- **Choke/Unchoke**: Bandwidth control
- **Interested/Not Interested**: Interest signaling
- **Have**: Notify about completed pieces
- **Bitfield**: List of available pieces
- **Request**: Request a specific block
- **Piece**: Send requested block data
- **Cancel**: Cancel a pending request
- **Keep-alive**: Maintain connection

## Code Structure

```
bittorrent-client/
├── metainfo/
│   ├── bencode.py          # Bencode encoding/decoding
│   └── torrent.py           # Torrent file parsing and infohash
├── tracker/
│   ├── http_tracker.py      # HTTP tracker client
│   └── udp_tracker.py       # UDP tracker client
├── peer/
│   ├── protocol.py          # Message encoding/decoding
│   ├── peer_state.py        # Peer state management
│   └── connection.py        # TCP peer connection handling
├── piece/
│   ├── block.py             # Block data model
│   ├── picker.py             # Piece selection strategy (rarest-first)
│   └── piece_manager.py     # Piece state and validation
├── storage/
│   ├── disk.py              # File I/O and piece mapping
│   └── resume.py            # Progress checkpoint management
└── downloader.py            # Main client orchestrator
```

### Module Descriptions

#### `metainfo/`
- **bencode.py**: Implements Bencode format (BitTorrent's encoding)
- **torrent.py**: Parses .torrent files, extracts metadata, calculates infohash

#### `tracker/`
- **http_tracker.py**: Communicates with HTTP trackers, parses responses
- **udp_tracker.py**: Implements UDP tracker protocol (connect + announce)

#### `peer/`
- **protocol.py**: Encodes/decodes BitTorrent protocol messages
- **peer_state.py**: Tracks peer state (choked, interested, bitfield, etc.)
- **connection.py**: Manages TCP connections, handshake, message handling

#### `piece/`
- **block.py**: Represents a block within a piece
- **picker.py**: Implements piece selection strategies:
  - Rarest-first: Download rarest pieces first
  - Random: Random selection for initial pieces
  - Endgame: Download any pending blocks when near completion
- **piece_manager.py**: Manages piece states, validates hashes, coordinates storage

#### `storage/`
- **disk.py**: Handles file I/O, pre-allocates files, maps pieces to file offsets
- **resume.py**: Saves/loads download progress for resuming

#### `downloader.py`
Main orchestrator that:
- Coordinates tracker announcements
- Manages multiple peer connections
- Implements download loop
- Handles progress reporting

## Usage

```bash
python downloader.py <torrent_file> [download_dir]
```

Example:
```bash
python downloader.py example.torrent ./downloads
```

## Features

- ✅ HTTP and UDP tracker support
- ✅ Multiple simultaneous peer connections
- ✅ Rarest-first piece selection
- ✅ Hash validation
- ✅ Resume capability
- ✅ Single-file and multi-file torrent support
- ✅ Progress tracking
- ✅ Automatic reconnection

## Security Considerations

- Path traversal protection in file storage
- Message size validation
- Connection timeout limits
- Input validation for torrent metadata

## Limitations

- No upload/seeding support (download only)
- No DHT support
- No peer exchange (PEX)
- Basic error handling

## Requirements

- Python 3.12+
- asyncio (built-in)
- Standard library only (no external dependencies)

## License

This is an educational implementation of the BitTorrent protocol.
